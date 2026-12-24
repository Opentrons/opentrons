from opentrons.drivers.barcode_scanner.rtscanner_driver import RTScanner
from serial.tools.list_ports import comports
import json

barcode_scanner_vid = 7851
barcode_scanne_pid = 61220


def get_scanner_port():
    ports = comports()
    for port in ports:
        if port.vid == barcode_scanner_vid and port.pid == barcode_scanne_pid:
            return port.device
    return None


def load_barcode_labels():
    with open("hardware_testing/drivers/barcode_scanner/barcode_labels.json", "r") as f:
        return json.load(f)


def evaluate_barcode(barcode: str, slot_number: int):
    barcode_labels = load_barcode_labels()
    if barcode in barcode_labels:
        return (barcode_labels[barcode], False)
    else:
        return ("Presence Check", True)


# async def main(scanner_port: str):
#     scanner = await RTScanner.create(scanner_port)
#     print(scanner.get_device_info().serial)
#     print(scanner.get_device_info().oem_serial)
#     print(scanner.get_device_info().manufacturing_date)
#     print(scanner.get_device_info().firmware_version)
#     print(scanner.get_device_info().decoder_version)
#     print(scanner.get_device_info().hardware_version)
#     print(scanner.get_device_info().product_name)
#     print(scanner.get_device_info().data_formating_version)
#     barcode = await scanner.scan_barcode()
#     result = evaluate_barcode(barcode)
#     print(f"Barcode: {barcode} is {result}")


# if __name__ == "__main__":
#     scanner_port = get_scanner_port()
#     asyncio.run(main(scanner_port))
