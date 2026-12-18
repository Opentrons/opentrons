"""opentrons_shared_data.data_files.types: types for data files."""

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Optional, Union

from pydantic import BaseModel, ConfigDict

from ..util import StrEnum


@dataclass(frozen=True)
class RunFileNameMetadata:
    """Data from the run used that may be used to build a finalized file name."""

    robot_name: str
    run_id: str
    run_created_at: datetime
    protocol_name: Optional[str]


class MimeType(StrEnum):
    """File mime types."""

    TEXT_CSV = "text/csv"
    IMAGE_JPEG = "image/jpeg"
    VIDEO_MP4 = "video/mp4"


class DataFileSource(Enum):
    """The source this data file is from."""

    UPLOADED = "uploaded"
    GENERATED = "generated"


class VideoSourceType(Enum):
    """An enum representing the source types for video."""

    LIVESTREAM = "livestream"


class DataFileInfo(BaseModel):
    """Metadata about a data file."""

    model_config = ConfigDict(frozen=True)

    id: str
    name: str
    path: str
    stored: bool
    generated: bool
    file_hash: str
    mime_type: MimeType
    created_at: datetime


@dataclass(frozen=True)
class CmdDataFileInfo:
    """Command metadata info utilized by data files."""

    command_id: str
    prev_command_id: str


class DataFileInfoWithCommands(DataFileInfo):
    """Data file info with associated command information."""

    command_info: CmdDataFileInfo


@dataclass(frozen=True)
class BaseInputOutputDataFileInfo:
    """Base metadata info for data files acting as input or output to a run."""

    run_id: str
    file_id: str


@dataclass(frozen=True)
class InputDataFileInfo(BaseInputOutputDataFileInfo):
    """Metadata of a data file used as input to a run."""

    command_info: None


@dataclass(frozen=True)
class OutputDataFileInfo(BaseInputOutputDataFileInfo):
    """Metadata of a data file used as output from a run."""

    command_info: CmdDataFileInfo


IODataFileInfo = Union[InputDataFileInfo, OutputDataFileInfo]
