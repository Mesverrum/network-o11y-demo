#!/usr/bin/env python3
"""Fixture tests for the NetBox topology source. No live NetBox required."""

from __future__ import annotations

import unittest

from netbox_source import direct_cable_candidates, edges_from_netbox


def iface(device: str, port: str, object_id: int) -> dict:
    return {
        "object_type": "dcim.interface",
        "object_id": object_id,
        "object": {"name": port, "device": {"name": device}},
    }


def patch(device: str, port: str, object_id: int, kind: str) -> dict:
    return {
        "object_type": kind,
        "object_id": object_id,
        "object": {"name": port, "device": {"name": device}},
    }


def circuit_term(object_id: int) -> dict:
    return {"object_type": "circuits.circuittermination", "object_id": object_id, "object": {}}


class NetBoxSourceTest(unittest.TestCase):
    def test_direct_cable_is_one_undirected_edge(self) -> None:
        cables = [{
            "id": 10,
            "a_terminations": [iface("spine1", "ethernet-1/1", 1)],
            "b_terminations": [iface("leaf1", "ethernet-1/49", 2)],
        }]
        edges = edges_from_netbox(cables)
        self.assertEqual(len(edges), 1)
        edge = edges[0]
        self.assertEqual(edge["src_device"], "leaf1")
        self.assertEqual(edge["dst_device"], "spine1")
        self.assertEqual(edge["evidence"], "netbox_cable")
        self.assertTrue(edge["trace_complete"])
        self.assertEqual(edge["discovery_proto"], "netbox")

    def test_circuit_keeps_both_cables_on_the_circuit(self) -> None:
        cables = [
            {
                "id": 21,
                "a_terminations": [circuit_term(7)],
                "b_terminations": [iface("spine1", "ethernet-1/3", 3)],
            },
            {
                "id": 22,
                "a_terminations": [circuit_term(8)],
                "b_terminations": [iface("leaf-br1", "ethernet-1/49", 4)],
            },
        ]
        circuits = {7: {"cid": "WAN-HQ-BR1", "side": "A"}, 8: {"cid": "WAN-HQ-BR1", "side": "Z"}}
        edges = edges_from_netbox(cables, circuits)
        self.assertEqual(
            {(e["src_device"], e["src_port"], e["dst_device"], e["dst_port"]) for e in edges},
            {
                ("circuit:WAN-HQ-BR1", "A", "spine1", "ethernet-1/3"),
                ("circuit:WAN-HQ-BR1", "Z", "leaf-br1", "ethernet-1/49"),
            },
        )
        self.assertTrue(all(e["evidence"] == "netbox_circuit" and e["circuit_id"] == "WAN-HQ-BR1" for e in edges))

    def test_trace_continuation_adds_passthrough_and_stops_when_netbox_stops(self) -> None:
        front = patch("pp-hq", "front-1", 30, "dcim.frontport")
        rear = patch("pp-hq", "rear-1", 31, "dcim.rearport")
        far = iface("leaf1", "ethernet-1/49", 2)
        cables = [{
            "id": 11,
            "a_terminations": [iface("spine1", "ethernet-1/1", 1)],
            "b_terminations": [front],
        }]
        continued = [[
            [iface("spine1", "ethernet-1/1", 1), {"id": 11}, front],
            [rear, {"id": 12}, far],
        ]]
        stopped = [[[iface("spine1", "ethernet-1/2", 9), {"id": 13}, patch("pp-hq", "front-2", 32, "dcim.frontport")]]]
        edges = edges_from_netbox(cables, traces=continued + stopped)
        kinds = {(e["src_port"], e["dst_port"], e["evidence"]) for e in edges}
        self.assertIn(("front-1", "rear-1", "netbox_passthrough"), kinds)
        self.assertNotIn(("front-2", "rear-2", "netbox_passthrough"), kinds)
        self.assertFalse(any(e["dst_port"] == "front-2" and e["evidence"] == "netbox_passthrough" for e in edges))

    def test_unequal_breakout_ends_are_not_paired(self) -> None:
        cables = [{
            "id": 40,
            "a_terminations": [iface("spine1", "ethernet-1/1", 1)],
            "b_terminations": [iface("leaf1", "ethernet-1/49", 2), iface("leaf1", "ethernet-1/50", 3)],
        }]
        self.assertEqual(edges_from_netbox(cables), [])

    def test_direct_sync_skips_existing_cables_and_patch_ends(self) -> None:
        existing = edges_from_netbox([{
            "id": 10,
            "a_terminations": [iface("spine1", "ethernet-1/1", 1)],
            "b_terminations": [iface("leaf1", "ethernet-1/49", 2)],
        }])
        candidates = direct_cable_candidates(
            [
                {"src_device": "leaf1", "src_port": "ethernet-1/49", "dst_device": "spine1", "dst_port": "ethernet-1/1"},
                {"src_device": "spine1", "src_port": "ethernet-1/2", "dst_device": "leaf2", "dst_port": "ethernet-1/49"},
                {"src_device": "spine1", "src_port": "ethernet-1/3", "dst_device": "pp-hq", "dst_port": "front-1", "dst_kind": "patch"},
            ],
            existing,
        )
        self.assertEqual(candidates, [{
            "src_device": "leaf2",
            "src_port": "ethernet-1/49",
            "dst_device": "spine1",
            "dst_port": "ethernet-1/2",
        }])


if __name__ == "__main__":
    unittest.main()
