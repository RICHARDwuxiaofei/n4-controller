import asyncio
import json
import re
import sys
from datetime import datetime
from importlib.metadata import version

from bleak import BleakScanner

FE95 = "0000fe95-0000-1000-8000-00805f9b34fb"

async def main():
    seen = set()
    matches = {}

    def on_advertisement(device, adv):
        seen.add(device.address)
        name = adv.local_name
        if device.address in matches and not name:
            name = matches[device.address]["name"]
        name_hit = any(re.search(r"cuk[\s_-]*tech|ad[\s_-]*1204|酷态科", n or "", re.I) for n in (name, device.name))
        fe95 = {u.lower(): b.hex() for u, b in adv.service_data.items() if u.lower() in (FE95, "fe95")}
        if not (name_hit or fe95 or device.address in matches):
            return
        row = matches.setdefault(device.address, {"address": device.address, "name": None, "advertised_name_match": False, "name_match": False, "fe95_service_data": [], "service_uuids": [], "manufacturer_ids": [], "strongest_rssi_dbm": int(adv.rssi), "packets": 0})
        row["name"] = name or row["name"] or (device.name if name_hit else None)
        row["advertised_name_match"] |= bool(re.search(r"cuk[\s_-]*tech|ad[\s_-]*1204|酷态科", adv.local_name or "", re.I))
        row["name_match"] |= name_hit
        for payload in fe95.values():
            if payload not in row["fe95_service_data"] and len(row["fe95_service_data"]) < 4:
                row["fe95_service_data"].append(payload)
        row["service_uuids"] = sorted(set(row["service_uuids"]) | {u.lower() for u in adv.service_uuids})
        row["manufacturer_ids"] = sorted(set(row["manufacturer_ids"]) | set(adv.manufacturer_data))
        row["strongest_rssi_dbm"] = max(row["strongest_rssi_dbm"], int(adv.rssi))
        row["packets"] += 1

    started_at = datetime.now().astimezone().isoformat()
    async with BleakScanner(detection_callback=on_advertisement, scanning_mode="passive"):
        await asyncio.sleep(15)
    print(json.dumps({"started_at": started_at, "scan_mode": "passive", "duration_seconds": 15, "bleak_version": version("bleak"), "devices_heard": len(seen), "candidates": sorted(matches.values(), key=lambda row: (not row["name_match"], -row["strongest_rssi_dbm"]))}, ensure_ascii=False, indent=2))

if __name__ == "__main__":
    # No BLE connections, pairing, GATT reads or writes; receive advertisements only.
    sys.stdout.reconfigure(encoding="utf-8")
    asyncio.run(main())
