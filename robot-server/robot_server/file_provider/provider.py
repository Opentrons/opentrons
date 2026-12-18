"""Executor for Protocol Engine File Provider callbacks."""

import asyncio
import hashlib
import logging
import os
from pathlib import Path
from typing import Annotated

from fastapi import Depends

from opentrons.protocol_engine.errors import (
    FileNameInvalidError,
    StorageLimitReachedError,
)
from opentrons.protocol_engine.resources.file_provider import (
    SPECIAL_CHARACTERS,
    FileData,
    ImageCaptureCmdFileNameMetadata,
    ReadCmdFileNameMetadata,
    UserDefinedCSVCmdFileNameMetadata,
    VideoFileData,
)
from opentrons.system import camera
from opentrons_shared_data.data_files import (
    CmdDataFileInfo,
    DataFileInfo,
    MimeType,
    OutputDataFileInfo,
)

from ..service.dependencies import get_current_time, get_unique_id
from robot_server.data_files.data_files_store import (
    DataFilesStore,
)
from robot_server.data_files.dependencies import (
    get_data_files_directory,
    get_data_files_store,
)
from robot_server.disk_monitor.dependencies import get_disk_monitor
from robot_server.disk_monitor.monitor import DiskMonitor
from robot_server.persistence.fastapi_dependencies import get_images_directory
from robot_server.service.notifications.publishers import (
    DataFilePublisher,
    get_data_file_publisher,
)
from robot_server.settings import RobotServerSettings, get_settings

log = logging.getLogger(__name__)


class FileProviderExecutor:
    """Executes file operations for the Protocol Engine File Provider."""

    def __init__(
        self,
        data_files_directory: Annotated[Path, Depends(get_data_files_directory)],
        images_directory: Annotated[Path, Depends(get_images_directory)],
        data_files_store: Annotated[DataFilesStore, Depends(get_data_files_store)],
        disk_monitor: Annotated[DiskMonitor, Depends(get_disk_monitor)],
        settings: Annotated[RobotServerSettings, Depends(get_settings)],
        publisher: Annotated[DataFilePublisher, Depends(get_data_file_publisher)],
    ) -> None:
        """Initialize the file provider executor.

        Params:
            data_files_directory: The directory to store engine-created files in during a protocol run.
            data_files_store: The data files store utilized for database interaction when creating files.
        """
        self._data_files_directory = data_files_directory
        self._images_directory = images_directory
        self._data_files_store = data_files_store
        self._disk_monitor = disk_monitor
        self._images_directory_max_size_mb = settings.images_directory_max_size_mb
        self._system_low_space_threshold_mb = settings.system_low_space_threshold_mb
        self._publisher = publisher

        # data file store is not generally safe for concurrent access.
        self._lock = asyncio.Lock()

    async def write_file_cb(self, file_data: FileData) -> DataFileInfo:
        """Write the provided file data to disk. Returns the `DataFileInfo` of the created file.

        If file_data contains a file_id then the file is already created and we append instead of create.

        Raises:
            A StorageLimitReachedError on disk space limit violations.
        """
        if (
            isinstance(file_data.command_metadata, ImageCaptureCmdFileNameMetadata)
            and self._disk_monitor.is_images_directory_over_limit()
        ):
            raise StorageLimitReachedError(
                message=f"Attempt to write file to disk exceeds file the "
                f"image file storage limit of {self._images_directory_max_size_mb}MB"
            )

        if self._disk_monitor.is_disk_space_low():
            raise StorageLimitReachedError(
                message=f"Attempt to write file to disk exceeds file the "
                f"system free disk space requirement of {self._system_low_space_threshold_mb}MB"
            )

        async with self._lock:
            file_exists = file_data.command_metadata.file_id is not None
            file_id = (
                file_data.command_metadata.file_id
                if file_data.command_metadata.file_id is not None
                else await get_unique_id()
            )
            final_filename = self._format_filename(file_data, file_id)
            final_filepath = self._format_filepath(
                filename=final_filename, file_id=file_id, file_data=file_data
            )
            md5sum = self._get_md5sum(file_data)
            command_id = file_data.command_metadata.command_id
            prev_command_id = file_data.command_metadata.prev_command_id

            os.makedirs(os.path.dirname(final_filepath), exist_ok=True)
            mode = "wb"
            if file_exists:
                mode = "ab"
            with open(file=final_filepath, mode=mode) as f:
                f.write(file_data.data)

            created_at = await get_current_time()
            file_info = DataFileInfo(
                id=file_id,
                name=final_filename,
                file_hash=md5sum,
                path=str(final_filepath),
                created_at=created_at,
                mime_type=file_data.mime_type,
                stored=True,
                generated=True,
            )
            output_file_info = OutputDataFileInfo(
                file_id=file_id,
                run_id=file_data.run_metadata.run_id,
                command_info=CmdDataFileInfo(
                    command_id=command_id, prev_command_id=prev_command_id
                ),
            )
            if not file_exists:
                await self._data_files_store.insert(file_info)
                await self._data_files_store.insert_output_file(output_file_info)

            if file_data.mime_type == MimeType.IMAGE_JPEG:
                self._publisher.publish_run_images(file_data.run_metadata.run_id)

            return file_info

    async def store_video_cb(self, video_file_data: VideoFileData) -> DataFileInfo:
        """Store video file data to disk from a source. Returns the `DataFileInfo` of the created file.

        Raises:
            A StorageLimitReachedError on disk space limit violations.
        """
        if (
            isinstance(
                video_file_data.command_metadata, ImageCaptureCmdFileNameMetadata
            )
            and self._disk_monitor.is_images_directory_over_limit()
        ):
            raise StorageLimitReachedError(
                message=f"Attempt to write file to disk exceeds file the "
                f"image file storage limit of {self._images_directory_max_size_mb}MB"
            )

        if self._disk_monitor.is_disk_space_low():
            raise StorageLimitReachedError(
                message=f"Attempt to write file to disk exceeds file the "
                f"system free disk space requirement of {self._system_low_space_threshold_mb}MB"
            )

        async with self._lock:
            file_id = await get_unique_id()
            final_filename = self._format_filename(video_file_data, file_id)
            final_filepath = self._format_filepath(
                filename=final_filename, file_id=file_id, file_data=video_file_data
            )
            command_id = video_file_data.command_metadata.command_id
            prev_command_id = video_file_data.command_metadata.prev_command_id

            os.makedirs(os.path.dirname(final_filepath), exist_ok=True)

            await camera.store_video(
                source=video_file_data.source, destination=final_filepath
            )

            md5sum = self._get_md5sum_of_file(final_filepath)

            created_at = await get_current_time()
            file_info = DataFileInfo(
                id=file_id,
                name=final_filename,
                file_hash=md5sum,
                path=str(final_filepath),
                created_at=created_at,
                mime_type=video_file_data.mime_type,
                stored=True,
                generated=True,
            )
            output_file_info = OutputDataFileInfo(
                file_id=file_id,
                run_id=video_file_data.run_metadata.run_id,
                command_info=CmdDataFileInfo(
                    command_id=command_id, prev_command_id=prev_command_id
                ),
            )
            await self._data_files_store.insert(file_info)
            await self._data_files_store.insert_output_file(output_file_info)

            return file_info

    def _format_filename(  # noqa: C901
        self, file_data: FileData | VideoFileData, file_id: str
    ) -> str:
        """Build the finalized filename."""

        def _string_cleanup(data: str) -> str:
            return "".join([char for char in data if char not in SPECIAL_CHARACTERS])

        if isinstance(file_data.command_metadata, ReadCmdFileNameMetadata):
            metadata = file_data.command_metadata
            base_name = metadata.base_filename

            if base_name.endswith(".csv"):
                base_name = base_name[:-4]

            return base_name + str(metadata.wavelength) + "nm.csv"
        elif isinstance(file_data.command_metadata, ImageCaptureCmdFileNameMetadata):
            cmd_metadata = file_data.command_metadata
            # Validate that provided base name does not contain invalid characters
            if cmd_metadata.base_filename is not None and set(
                SPECIAL_CHARACTERS
            ).intersection(set(cmd_metadata.base_filename)):
                raise FileNameInvalidError(
                    message=f"Base filename metadata provided invalid character(s): {SPECIAL_CHARACTERS.intersection(set(cmd_metadata.base_filename))}"
                )
            base_name = (
                f"{cmd_metadata.base_filename}_" if cmd_metadata.base_filename else ""
            )
            robot_name = _string_cleanup(file_data.run_metadata.robot_name)
            protocol_name = (
                _string_cleanup(file_data.run_metadata.protocol_name)
                if file_data.run_metadata.protocol_name is not None
                else ""
            )

            filename = (
                base_name
                + robot_name
                + "_"
                + protocol_name
                + "_"
                + str(file_data.run_metadata.run_created_at.strftime("%Y%m%d-%H%M%S"))
                + "_"
                + str(cmd_metadata.step_number)
                + "_"
                + str(cmd_metadata.command_timestamp.strftime("%Y%m%d-%H%M%S"))
            )
            if file_data.mime_type is MimeType.IMAGE_JPEG:
                filename += ".jpeg"
            elif file_data.mime_type is MimeType.VIDEO_MP4:
                filename += ".mp4"
            else:
                raise FileNameInvalidError(
                    message=f"Base file data mime-type provided invalid type for image storage: {file_data.mime_type}"
                )
            return filename
        elif isinstance(file_data.command_metadata, UserDefinedCSVCmdFileNameMetadata):
            filename = file_data.command_metadata.filename
            if not filename.endswith(".csv"):
                filename = f"{filename}.csv"
            return filename
        else:
            return f"{file_id}.dat"

    def _format_filepath(
        self, filename: str, file_id: str, file_data: FileData | VideoFileData
    ) -> Path:
        """Given a finalized filename, return the full filepath for the filename."""
        if isinstance(file_data.command_metadata, ReadCmdFileNameMetadata):
            return self._data_files_directory / file_id / filename
        elif isinstance(file_data.command_metadata, ImageCaptureCmdFileNameMetadata):
            return self._images_directory / file_data.run_metadata.run_id / filename
        else:
            return self._data_files_directory / filename

    def _get_md5sum(self, file_data: FileData) -> str:
        """Returns the md5 checksum of the provided file data."""
        return hashlib.md5(file_data.data).hexdigest()

    def _get_md5sum_of_file(self, filepath: Path) -> str:
        """Returns the md5 checksum of a file at the provided path."""
        with open(filepath, "rb") as f:
            return hashlib.file_digest(f, "md5").hexdigest()
