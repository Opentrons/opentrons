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