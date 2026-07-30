import asyncio
from bleak import BleakClient

ADDRESS = "07:9A:DF:0F:77:A0"  # paste address from above

async def main():
    async with BleakClient(ADDRESS) as client:
        services = await client.get_services()
        for s in services:
            print(f"\nService: {s.uuid}")
            for c in s.characteristics:
                print(f"  {c.uuid} [{', '.join(c.properties)}]")

asyncio.run(main())
