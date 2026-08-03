"""TikTok Touch Ring J09 (zhuhai_jieli, VID 0x248A / PID 0x8251) BLE HID
wire format, reverse engineered from live capture.

Digitizer report (report ID 0x05, 11 bytes):
    [0]=0x05  [1]=state (3=touching, 0=released)  [2]=0x00 (pad)
    [3:5]=X uint16 LE   [5:7]=Y uint16 LE   [7:9] and [9:11]=constant (unused)
  Swiping up/down/left/right moves X/Y in the matching screen-coordinate
  direction (X increases rightward, Y increases downward) -- no sign flip
  needed when mapping deltas to CGEvent coordinates. The sensor only reports
  on movement -- a stationary touch produces no further reports after the
  initial touch-down, and a truly still hold produces no reports at all.

Consumer report (report ID 0x02, 4 bytes):
    [0]=0x02  [1]=0x00  [2]=0x00  [3]=bitmask (1=Button O, 8=Button II)
  Bitmask is 0 on release. Button I produces NO HID report on this device
  (confirmed silent on both channels) -- it can't be used as a trigger.
"""
from dataclasses import dataclass
from typing import Optional, Union

import hid

VENDOR_ID = 0x248A
PRODUCT_ID = 0x8251


@dataclass
class DigitizerReport:
    touching: bool
    x: int
    y: int


@dataclass
class ConsumerReport:
    buttons: int  # bitmask: 1=Button O, 8=Button II


def parse_report(data: bytes) -> Optional[Union[DigitizerReport, ConsumerReport]]:
    if not data:
        return None
    report_id = data[0]
    if report_id == 0x05 and len(data) >= 7:
        return DigitizerReport(
            touching=(data[1] == 3),
            x=int.from_bytes(data[3:5], "little"),
            y=int.from_bytes(data[5:7], "little"),
        )
    if report_id == 0x02 and len(data) >= 4:
        return ConsumerReport(buttons=data[3])
    return None


def find_path():
    for d in hid.enumerate():
        if d["vendor_id"] == VENDOR_ID and d["product_id"] == PRODUCT_ID:
            return d["path"]
    return None
