"""End-to-end, loopback-only tests for the three optional device protocols."""

import asyncio
from contextlib import ExitStack
from importlib.util import find_spec
import json
from pathlib import Path
import socket
import sys
from types import SimpleNamespace
import unittest

if any(find_spec(name) is None for name in ("asyncua", "amqtt", "paho", "pymodbus")):
    reason = "Install factory_lab/devices/requirements.txt in a separate virtual environment."
    if __name__ == "__main__":
        raise SystemExit(reason)
    raise unittest.SkipTest(reason)

from asyncua import Client, ua
import paho.mqtt.client as mqtt
from pymodbus.client import AsyncModbusTcpClient

import bridge

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from server import Handler, Lab
from test_lab import serve


def ports():
    with ExitStack() as stack:
        sockets = []
        for _ in range(3):
            s = stack.enter_context(socket.socket())
            s.bind((bridge.HOST, 0))
            sockets.append(s.getsockname()[1])
        return SimpleNamespace(mqtt=sockets[0], modbus=sockets[1], opcua=sockets[2])


class DeviceTests(unittest.IsolatedAsyncioTestCase):
    def test_snapshot(self):
        lab = Lab()
        state = lab.snapshot()
        data = bridge.packet(state)
        self.assertEqual(len(bridge.registers(data)), 24)
        self.assertNotIn("mes", data)
        self.assertNotIn("order", data)
        state["stations"][0]["temp"] = float("nan")
        with self.assertRaises(ValueError):
            bridge.packet(state)

    def test_device_query_omits_history_and_rejects_non_numeric_samples(self):
        lab = Lab()
        for _ in range(123):
            lab.step()
        with serve(Handler, lab=lab) as source:
            compact = bridge.fetch(source)
        self.assertEqual(bridge.packet(compact), bridge.packet(lab.snapshot()))
        self.assertEqual(set(compact), {"run_id", "produced", "paused", "tick", "stations"})
        for bad in (True, False, "0", None, float("inf"), -1):
            compact["stations"][0]["temp"] = bad
            with self.assertRaises(ValueError):
                bridge.packet(compact)

    async def test_loopback(self):
        lab = Lab()
        with serve(Handler, lab=lab) as source:
            first = bridge.packet(bridge.fetch(source))
            servers = ports()
            async with bridge.devices(servers, first) as publish:
                async with Client(
                    f"opc.tcp://127.0.0.1:{servers.opcua}/factory-lab/"
                ) as ua_client:
                    ns = await ua_client.get_namespace_index(bridge.NAMESPACE)
                    score = ua_client.get_node(ua.NodeId("PRESS-02.score", ns))
                    self.assertEqual(
                        await score.read_value(), first["stations"]["PRESS-02"]["score"]
                    )
                    self.assertNotIn(
                        ua.AccessLevel.CurrentWrite, await score.get_access_level()
                    )
                    mb = AsyncModbusTcpClient("127.0.0.1", port=servers.modbus)
                    self.assertTrue(await mb.connect())
                    try:
                        registers = await mb.read_input_registers(
                            0, count=24, device_id=1
                        )
                        self.assertEqual(registers.registers, bridge.registers(first))
                        loop = asyncio.get_running_loop()
                        subscribed = asyncio.Event()
                        queue = asyncio.Queue()
                        subscriber = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
                        subscriber.on_connect = lambda client, *_: client.subscribe(
                            bridge.TOPIC
                        )
                        subscriber.on_subscribe = lambda *_: loop.call_soon_threadsafe(
                            subscribed.set
                        )

                        def on_msg(client, userdata, message):
                            loop.call_soon_threadsafe(
                                queue.put_nowait, json.loads(message.payload)
                            )

                        subscriber.on_message = on_msg
                        await asyncio.to_thread(
                            subscriber.connect, "127.0.0.1", servers.mqtt
                        )
                        subscriber.loop_start()
                        try:
                            await asyncio.wait_for(subscribed.wait(), timeout=5)
                            lab.step()
                            update = bridge.packet(bridge.fetch(source))
                            for item in (update, dict(update, online=False)):
                                await publish(item)
                                msg = await asyncio.wait_for(queue.get(), timeout=5)
                                self.assertEqual(msg, item)
                                snapshot = ua_client.get_node(ua.NodeId("snapshot", ns))
                                self.assertEqual(
                                    json.loads(await snapshot.read_value()), item
                                )
                                response = await mb.read_input_registers(
                                    0, count=24, device_id=1
                                )
                                self.assertEqual(
                                    response.registers, bridge.registers(item)
                                )
                        finally:
                            subscriber.disconnect()
                            await asyncio.to_thread(subscriber.loop_stop)
                    finally:
                        mb.close()


if __name__ == "__main__":
    unittest.main()
