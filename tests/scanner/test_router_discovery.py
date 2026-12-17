"""Exercise routing evidence and scan request counts with real BACnet addresses."""
import asyncio
import importlib.util
import ipaddress
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from bacpypes3.apdu import IAmRequest
from bacpypes3.basetypes import ObjectTypesSupported, ServicesSupported
from bacpypes3.pdu import Address
from bacpypes3.rdf.core import BACNET, BACnetURI
from rdflib import Graph, Literal, RDF

# The scanner only uses VOLTTRON here to configure logging. Network and RDF
# behavior below use real BACpypes3 and rdflib, without requiring a running agent.
if importlib.util.find_spec("volttron") is None:
    with patch.dict(sys.modules, {
        "volttron.platform.agent": SimpleNamespace(
            utils=SimpleNamespace(setup_logging=lambda: None)
        ),
    }):
        from Grasshopper.grasshopper.bacpypes3_scanner import bacpypes3_scanner
        # Keep production modules cached after removing the external logging
        # stub, so agent and scanner tests patch the same class objects.
        production_modules = {
            name: module for name, module in sys.modules.items()
            if name.startswith("Grasshopper.")
        }
    sys.modules.update(production_modules)
else:
    from Grasshopper.grasshopper.bacpypes3_scanner import bacpypes3_scanner
from Grasshopper.grasshopper.rdf_components import BBMDNode, DeviceNode


@pytest.fixture
def scan(monkeypatch):
    monkeypatch.setattr(bacpypes3_scanner, "_get_system_interfaces", lambda _: [])
    scanner = bacpypes3_scanner(
        {"address": "192.168.1.10/24"}, Graph(), [], ["192.168.1.0/24"],
        scan_low_limit=0, scan_high_limit=1,
    )
    graph = Graph()
    scanner.scanner_node = DeviceNode(graph, BACnetURI["//scanner"])
    return scanner, graph


def iam(instance=12, source="101:7", router="192.168.1.5:47809"):
    packet = IAmRequest()
    packet.iAmDeviceIdentifier = ("device", instance)
    packet.vendorID = 1
    packet.pduSource = Address(source)
    if router:
        packet.pduSource.addrRoute = Address(router)
    return packet


def advertisement(source, networks):
    return (None, SimpleNamespace(pduSource=Address(source), iartnNetworkList=networks))


def test_passive_route_learning_retains_late_replies_and_delegates(scan):
    async def run():
        scanner, graph = scan
        app = SimpleNamespace(
            indication=AsyncMock(),
            nse=SimpleNamespace(IAmRouterToNetwork=AsyncMock()),
        )
        indication, announcement = app.indication, app.nse.IAmRouterToNetwork
        scanner._observe_discovery(app, graph)
        await app.indication(iam())
        await app.indication(iam(source="102:8"))
        indication.assert_awaited()
        assert set(scanner.network_to_routers) == {101, 102}
        router = scanner.router_endpoints["192.168.1.5:47809"]
        assert (router.node_iri, RDF.type, BACNET.Router) in graph
        assert (router.node_iri, BACNET["address"], Literal("192.168.1.5:47809")) in graph
        _, packet = advertisement("192.168.1.6", [103])
        await app.nse.IAmRouterToNetwork(None, packet)
        announcement.assert_awaited_once_with(None, packet)
        assert 103 in scanner.network_to_routers
    asyncio.run(run())


def test_direct_device_and_forwarded_bbmd_are_not_router_evidence(scan):
    scanner, graph = scan
    response = iam(source="192.168.1.9", router=None)
    response.npduSADR = Address("192.168.2.9")
    scanner._observe_device_route(response, graph)
    assert scanner.router_endpoints == {}
    scanner._observe_device_route(iam(router=None), graph)
    assert scanner.router_endpoints == {}


def test_route_keys_keep_ports_and_reused_station_addresses_separate(scan):
    scanner, graph = scan
    first = iam(router="192.168.1.5")
    second = iam(router="192.168.1.5:47809")
    assert scanner._start_device(first, graph) is not None
    assert scanner._start_device(second, graph) is not None
    assert scanner._start_device(first, graph) is None
    assert len(scanner.router_endpoints) == 2
    assert len(scanner.network_to_routers[101]) == 2


def test_router_promotion_keeps_metadata_bbmd_type_and_inbound_links(scan):
    scanner, graph = scan
    endpoint = "192.168.1.5:47809"
    node = BBMDNode(graph, BACnetURI["//12"])
    node.add_connection(BACNET["device-name"], Literal("gateway"))
    graph.add((BACnetURI["//other"], BACNET["reference"], node.node_iri))
    scanner._remember_device(Address(endpoint), node, graph)
    router = scanner._record_router(Address(endpoint), [101], graph, "routed-iam")
    assert router.node_iri == node.node_iri
    assert (node.node_iri, BACNET["device-name"], Literal("gateway")) in graph
    assert (BACnetURI["//other"], BACNET["reference"], node.node_iri) in graph
    assert all((node.node_iri, RDF.type, role) in graph for role in (
        BACNET.Device, BACNET.Router, BACNET.BBMD,
    ))


def test_router_first_then_device_keeps_router_identity(scan):
    scanner, graph = scan
    scanner._observe_device_route(iam(), graph)
    response = iam(source="192.168.1.5:47809", router=None)
    iri = scanner._start_device(response, graph)
    assert iri == scanner.router_endpoints[str(response.pduSource)].node_iri
    device = DeviceNode(graph, iri)
    scanner._remember_device(response.pduSource, device, graph)
    assert (iri, RDF.type, BACNET.Device) in graph
    assert (iri, RDF.type, BACNET.Router) in graph


def test_queries_inventory_once_and_rechecks_network_coverage(scan):
    async def run():
        scanner, graph = scan
        scanner._observe_device_route(iam(), graph)
        scanner.scanned_networks.update({102, 103})
        query = AsyncMock(side_effect=[
            [], [advertisement("192.168.1.5:47809", [101, 102, 103])],
        ])
        app = SimpleNamespace(nse=SimpleNamespace(who_is_router_to_network=query))
        await scanner.get_router_networks(app, graph)
        await scanner.get_router_networks(app, graph)
        assert query.await_count == 2
        assert query.await_args_list[1].kwargs["destination"] == Address("192.168.1.5:47809")
        assert set(scanner.network_to_routers) == {101, 102, 103}
    asyncio.run(run())


def test_advertisement_skips_router_reclassification(scan):
    async def run():
        scanner, graph = scan
        scanner._observe_device_route(iam(), graph)
        query = AsyncMock(return_value=[advertisement("192.168.1.5:47809", [101])])
        await scanner.get_router_networks(SimpleNamespace(nse=SimpleNamespace(
            who_is_router_to_network=query,
        )), graph)
        query.assert_awaited_once_with(network=None, destination=None)
    asyncio.run(run())


@pytest.mark.parametrize("result", [None, [], OSError("unreachable")])
def test_bbmd_checks_are_not_repeated_by_infrastructure_discovery(scan, result):
    async def run():
        scanner, graph = scan
        address = Address("192.168.1.5")
        node = DeviceNode(graph, BACnetURI["//12"])
        scanner.scanned_device_ips[ipaddress.ip_address("192.168.1.5")] = node
        scanner.subnets = []  # Only this endpoint is a candidate.
        probe = AsyncMock(side_effect=result) if isinstance(result, Exception) else AsyncMock(return_value=result)
        ase = SimpleNamespace(read_broadcast_distribution_table=probe, forwarded_npdu_sources=set())
        await scanner.check_if_device_is_bbmd(ase, address)
        await scanner.check_if_device_is_bbmd(ase, address)
        await scanner.discover_bbmds(ase, graph)
        probe.assert_awaited_once()
    asyncio.run(run())


def test_supported_capabilities_written_to_graph_once_including_unknown_bits(scan):
    async def run():
        scanner, graph = scan
        response = iam(source="192.168.1.9", router=None)
        node = DeviceNode(graph, BACnetURI["//12"])
        services = ServicesSupported(["read-property", "who-is", 80])
        objects = ObjectTypesSupported(["device", "network-port"])
        values = {"protocol-services-supported": services, "protocol-object-types-supported": objects}
        app = SimpleNamespace(read_property=AsyncMock(side_effect=lambda a, d, p: values.get(p, "metadata")))
        for _ in range(2):
            await scanner.read_device_properties(app, node, response.pduSource, response.iAmDeviceIdentifier)
        assert app.read_property.await_count == 5
        assert str(graph.value(node.node_iri, BACNET["protocol-services-supported"])) == "read-property;who-is;80"
        assert str(graph.value(node.node_iri, BACNET["protocol-object-types-supported"])) == "device;network-port"
    asyncio.run(run())


def test_missing_capability_property_does_not_block_other_properties_or_prove_nonrouter(scan):
    async def run():
        scanner, graph = scan
        response = iam()
        node = DeviceNode(graph, BACnetURI["//12"])
        def read(address, device, prop):
            if prop == "protocol-services-supported":
                raise RuntimeError("unknown-property")
            if prop == "protocol-object-types-supported":
                return ObjectTypesSupported([])
            return "metadata"
        app = SimpleNamespace(read_property=AsyncMock(side_effect=read))
        await scanner.read_device_properties(app, node, response.pduSource, response.iAmDeviceIdentifier)
        scanner._observe_device_route(response, graph)
        assert graph.value(node.node_iri, BACNET["protocol-services-supported"]) is None
        assert graph.value(node.node_iri, BACNET["protocol-object-types-supported"]) == Literal("")
        assert scanner.network_to_routers[101]
    asyncio.run(run())


def test_full_scan_deduplicates_enrichment_across_whois_ranges(scan):
    async def run():
        scanner, graph = scan
        scanner.device_broadcast_empty_step_size = 0
        scanner.read_device_properties = AsyncMock()
        scanner.read_device_object_signature = AsyncMock()
        response = iam(source="192.168.1.9", router=None)
        app = SimpleNamespace(who_is=AsyncMock(return_value=[response]))
        ase = SimpleNamespace(read_broadcast_distribution_table=AsyncMock(return_value=None))
        await scanner.get_device_objects(app, ase, graph)
        assert app.who_is.await_count == 2
        scanner.read_device_properties.assert_awaited_once()
        scanner.read_device_object_signature.assert_awaited_once()
        ase.read_broadcast_distribution_table.assert_awaited_once()
    asyncio.run(run())


def test_graph_display_preserves_router_role_and_capability_attributes(scan):
    from Grasshopper.grasshopper.api import build_networkx_graph
    scanner, graph = scan
    endpoint = Address("192.168.1.5")
    device = DeviceNode(graph, BACnetURI["//12"])
    device.add_connection(BACNET["protocol-services-supported"], Literal("read-property;who-is"))
    scanner._remember_device(endpoint, device, graph)
    scanner._record_router(endpoint, [101], graph, "routed-iam")
    _, nodes, _ = build_networkx_graph(graph)
    assert nodes[str(device.node_iri)]["type"] == "Router"
    assert nodes[str(device.node_iri)]["protocol-services-supported"] == "read-property;who-is"


def test_scavenge_overlapping_ranges_enrich_once_and_keep_listening(scan):
    from unittest.mock import Mock
    from bacpypes3.ipv4.service import BVLLServiceAccessPoint
    async def run():
        scanner, graph = scan
        scanner.low_limit, scanner.high_limit = 9, 13
        scanner.scavenge_margin = scanner.scavenge_gap_threshold = 1
        for instance in (10, 12):
            scanner.prev_graph.add((BACnetURI["//" + str(instance)], BACNET["device-instance"], Literal(instance)))
        app = SimpleNamespace(
            nsap=SimpleNamespace(local_adapter=SimpleNamespace(clientPeer=BVLLServiceAccessPoint())),
            indication=AsyncMock(), nse=SimpleNamespace(IAmRouterToNetwork=AsyncMock()),
            read_property=AsyncMock(return_value="metadata"), close=Mock(),
        )
        async def whois(*args):
            # A late response must still contribute routing evidence.
            await app.indication(iam())
            return [iam(instance=11, source="192.168.1.9", router=None)]
        app.who_is = AsyncMock(side_effect=whois)
        scanner.set_application = AsyncMock(return_value=app)
        scanner.set_scanner_node = AsyncMock()
        scanner.read_device_object_signature = AsyncMock()
        scanner.get_router_networks = AsyncMock()
        scanner.discover_bbmds = AsyncMock()
        scanner.set_subnet_network = AsyncMock()
        bdt = AsyncMock(return_value=None)
        with patch("Grasshopper.grasshopper.bacpypes3_scanner.BVLLServiceElement.read_broadcast_distribution_table", bdt):
            await scanner.scavenge_scan(graph)
        assert app.who_is.await_count == 2
        assert app.read_property.await_count == 5
        bdt.assert_awaited_once()
        scanner.read_device_object_signature.assert_awaited_once()
        assert scanner.network_to_routers[101]
        app.close.assert_called_once()
    asyncio.run(run())


def test_real_stack_preserves_received_next_hop_for_passive_discovery(scan):
    from bacpypes3.comm import bind
    from bacpypes3.netservice import NetworkServiceAccessPoint, NetworkServiceElement
    from bacpypes3.npdu import NPDU
    async def run():
        scanner, graph = scan
        nsap, nse = NetworkServiceAccessPoint(), NetworkServiceElement()
        bind(nse, nsap)
        adapter = SimpleNamespace(adapterNet=None, adapterAddr=Address("192.168.1.10"))
        nsap.adapters[None] = nsap.local_adapter = adapter
        upstream = SimpleNamespace(confirmation=AsyncMock())
        nsap.serverPeer = upstream
        packet = NPDU(source=Address("192.168.1.5:47809"), destination=adapter.adapterAddr)
        packet.npduSADR = Address("101:7")
        await nsap.process_npdu(adapter, packet)
        source = upstream.confirmation.await_args.args[0].pduSource
        assert source.addrRoute == Address("192.168.1.5:47809")
        response = iam(router=None)
        response.pduSource = source
        scanner._observe_device_route(response, graph)
        assert "192.168.1.5:47809" in scanner.router_endpoints
    asyncio.run(run())


def test_observer_preserves_real_router_cache_and_query_future(scan):
    from bacpypes3.comm import bind
    from bacpypes3.netservice import NetworkServiceAccessPoint, NetworkServiceElement, WhoIsRouterToNetworkFuture
    from bacpypes3.npdu import IAmRouterToNetwork
    async def run():
        scanner, graph = scan
        nsap, nse = NetworkServiceAccessPoint(), NetworkServiceElement()
        bind(nse, nsap)
        adapter = SimpleNamespace(adapterNet=None)
        nsap.adapters[None] = adapter
        app = SimpleNamespace(indication=AsyncMock(), nse=nse)
        scanner._observe_discovery(app, graph)
        future = WhoIsRouterToNetworkFuture(nse, network=101)
        nse.who_is_router_to_network_futures.append(future)
        packet = IAmRouterToNetwork([101], source=Address("192.168.1.5"))
        await nse.IAmRouterToNetwork(adapter, packet)
        assert (await future.future)[0][1] is packet
        assert await nsap.router_info_cache.get_router_dnets(None, Address("192.168.1.5")) == {101}
        assert scanner.network_to_routers[101]
        await asyncio.sleep(0)  # Run the stack's completed-future cleanup callback.
        assert nse.who_is_router_to_network_futures == []
    asyncio.run(run())


def test_silent_router_keeps_observed_route_without_repeated_queries(scan):
    async def run():
        scanner, graph = scan
        scanner._observe_device_route(iam(), graph)
        query = AsyncMock(side_effect=asyncio.TimeoutError)
        app = SimpleNamespace(nse=SimpleNamespace(who_is_router_to_network=query))
        await scanner.get_router_networks(app, graph)
        await scanner.get_router_networks(app, graph)
        assert query.await_count == 2  # One broadcast and one inventory query.
        assert scanner.network_to_routers[101]
        assert "192.168.1.5:47809" not in scanner._advertised_routers
    asyncio.run(run())
