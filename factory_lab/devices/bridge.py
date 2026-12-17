"""Display the simulated inspection line over three read-only loopback interfaces.

No device discovery, external hosts, commands, production network or real PLC.
Install the optional dependencies separately. See ../REPLAY.md.
"""

import argparse
import asyncio
from contextlib import AsyncExitStack, asynccontextmanager
import http.client
import json
import logging
import math

from amqtt.broker import Broker
from asyncua import Server, ua
from pymodbus.constants import ExcCodes
from pymodbus.server import ModbusTcpServer
from pymodbus.simulator import DataType, SimData, SimDevice


HOST = "127.0.0.1"
TOPIC = "factory-lab/simulated/line"
NAMESPACE = "urn:factory-lab:simulated"
IDS = ("FEED-01", "PRESS-02", "PACK-03")
SCALES = {"temp": 100, "vibration": 1000, "noise": 100, "power": 1000, "score": 10}
WORDS = 6 + len(IDS) * 6


def fetch(port):
    """Polling /api/state counts as an active viewer and advances the demo."""
    conn = http.client.HTTPConnection(HOST, port, timeout=2)
    try:
        conn.request("GET", "/api/state?device=1")
        response = conn.getresponse()
        if response.status != 200:
            raise ValueError("Expected a local Factory Lab snapshot")
        return json.loads(response.read(262144))
    finally:
        conn.close()


def packet(state):
    """Allow only synthetic machine values, excluding user/receipt details."""
    if type(state["paused"]) is not bool or not isinstance(state["run_id"], str) or not state["run_id"]:
        raise ValueError("Invalid line state")
    for key in ("tick", "produced"):
        if type(state[key]) is not int or not 0 <= state[key] < 2**32:
            raise ValueError("Invalid line counter")
    stations = {}
    for sid, row in zip(IDS, state["stations"], strict=True):
        if row["id"] != sid or type(row["running"]) is not bool:
            raise ValueError("Unexpected machine")
        values = {}
        for key, scale in SCALES.items():
            if type(row[key]) not in (int, float):
                raise ValueError("Expected a numeric measurement")
            value = float(row[key])
            if not math.isfinite(value) or not 0 <= value * scale <= 65535:
                raise ValueError("Value out of simulated range")
            values[key] = value
        stations[sid] = dict(running=row["running"], **values)
    return dict(
        simulated=True,
        online=True,
        run_id=state["run_id"],
        tick=state["tick"],
        produced=state["produced"],
        paused=state["paused"],
        stations=stations,
    )


def registers(data):
    tick, produced = data["tick"], data["produced"]
    result = [
        int(data["online"]),
        tick >> 16,
        tick & 65535,
        produced >> 16,
        produced & 65535,
        int(data["paused"]),
    ]
    for sid in IDS:
        row = data["stations"][sid]
        result.extend(round(row[k] * scale) for k, scale in SCALES.items())
        result.append(int(row["running"]))
    return result


@asynccontextmanager
async def modbus(port, data):
    latest = registers(data)

    async def on_read(function_code, start_address, address, count, values, changes):
        if function_code != 4 or changes is not None:
            return ExcCodes.ILLEGAL_FUNCTION
        values[:WORDS] = latest
        return None

    async def publish(update):
        latest[:] = registers(update)

    block = SimData(0, count=WORDS, datatype=DataType.UINT16, readonly=True)
    device = SimDevice(id=1, simdata=block, action=on_read)
    server = ModbusTcpServer(device, address=(HOST, port))
    try:
        await server.serve_forever(background=True)
        yield publish
    finally:
        await server.shutdown()


@asynccontextmanager
async def mqtt(port):
    # Permit subscriptions only. The simulator uses the broker's internal feed.
    broker = Broker(
        config={
            "listeners": {"default": {"type": "tcp", "bind": f"{HOST}:{port}"}},
            "plugins": {
                "amqtt.plugins.authentication.AnonymousAuthPlugin": {
                    "allow_anonymous": True
                },
                "amqtt.plugins.topic_checking.TopicAccessControlListPlugin": {
                    "publish_acl": {"anonymous": []},
                    "acl": {"anonymous": [TOPIC]},
                },
            },
        }
    )

    async def publish(data):
        message = json.dumps(data, separators=(",", ":"), allow_nan=False).encode()
        await broker.internal_message_broadcast(TOPIC, message, qos=0)

    await broker.start()
    try:
        yield publish
    finally:
        await broker.shutdown()


def node_values(data):
    for key in ("online", "paused", "run_id", "produced"):
        yield key, data[key]
    for sid in IDS:
        for key, value in data["stations"][sid].items():
            yield sid + "." + key, value
    # Consumers needing a single coherent view can read this one value.
    yield "snapshot", json.dumps(data, separators=(",", ":"), allow_nan=False)
    yield "tick", data["tick"]


@asynccontextmanager
async def opcua(port, data):
    server = Server()
    await server.init()
    server.set_endpoint(f"opc.tcp://{HOST}:{port}/factory-lab/")
    server.set_server_name("Factory Lab · simulation")
    server.set_security_policy([ua.SecurityPolicyType.NoSecurity])
    server.set_identity_tokens([ua.AnonymousIdentityToken])
    ns = await server.register_namespace(NAMESPACE)
    root = await server.nodes.objects.add_object(
        ua.NodeId("line", ns), ua.QualifiedName("SimulatedLine", ns)
    )
    nodes = {}
    previous = dict(node_values(data))
    for key, value in previous.items():
        node = await root.add_variable(
            ua.NodeId(key, ns), ua.QualifiedName(key, ns), value
        )
        await node.set_read_only()
        nodes[key] = node

    async def publish(update):
        for key, value in node_values(update):
            if value != previous[key]:
                await nodes[key].write_value(value)
                previous[key] = value

    async with server:
        yield publish


@asynccontextmanager
async def devices(ports, first):
    publishers = []
    async with AsyncExitStack() as stack:
        if ports.mqtt:
            publishers.append(await stack.enter_async_context(mqtt(ports.mqtt)))
        if ports.modbus:
            publishers.append(
                await stack.enter_async_context(modbus(ports.modbus, first))
            )
        if ports.opcua:
            publishers.append(
                await stack.enter_async_context(opcua(ports.opcua, first))
            )

        async def publish(data):
            for target in publishers:
                await target(data)

        yield publish


async def run(args):
    state = packet(await asyncio.to_thread(fetch, args.source))
    async with devices(args, state) as publish:
        print(
            f"Simulation on {HOST} | MQTT {args.mqtt} | Modbus TCP {args.modbus} | OPC UA {args.opcua}",
            flush=True,
        )
        while True:
            try:
                state = packet(await asyncio.to_thread(fetch, args.source))
            except (
                OSError,
                http.client.HTTPException,
                ValueError,
                TypeError,
                KeyError,
                OverflowError,
            ):
                if state["online"]:
                    logging.warning("Source unavailable. Marking last sample offline.")
                state = dict(state, online=False)
            await publish(state)
            await asyncio.sleep(args.interval)


def options():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source", type=int, default=8765, help="Local Factory Lab HTTP port"
    )
    parser.add_argument(
        "--mqtt", type=int, default=18883, help="MQTT port (0 disables)"
    )
    parser.add_argument(
        "--modbus", type=int, default=15020, help="Modbus TCP port (0 disables)"
    )
    parser.add_argument(
        "--opcua", type=int, default=14840, help="OPC UA port (0 disables)"
    )
    parser.add_argument(
        "--interval", type=float, default=1, help="Sample interval in seconds"
    )
    args = parser.parse_args()
    ports = [args.source] + [p for p in (args.mqtt, args.modbus, args.opcua) if p]
    if (
        len(ports) < 2
        or len(ports) != len(set(ports))
        or not all(1024 <= p <= 65535 for p in ports)
        or not 0.1 <= args.interval <= 60
    ):
        parser.error(
            "Choose distinct local ports 1024-65535, at least one interface and a 0.1-60s interval."
        )
    return args


if __name__ == "__main__":
    try:
        asyncio.run(run(options()))
    except KeyboardInterrupt:
        pass
    except (
        OSError,
        http.client.HTTPException,
        ValueError,
        KeyError,
        TypeError,
        OverflowError,
    ) as error:
        raise SystemExit(
            f"Check the local Factory Lab URL and ports. {error}"
        ) from error
