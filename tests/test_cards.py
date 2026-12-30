"""Tests for the AMD GPU card registry and safe-envelope resolution.

Covers known-card matching, the conservative generic fallback for unknown
GPUs, driver-reported value precedence, and card-aware power-cap estimation.
"""
import copy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.cards import (  # noqa: E402
    CARD_PROFILES,
    GENERIC_SAFETY,
    card_safety_for_name,
    find_card_profile,
    generic_safety,
    resolve_card,
)
from engine.safety import DEFAULT_SAFETY, estimated_power_cap_w, validate_safety  # noqa: E402


class CardRegistryTests(unittest.TestCase):
    def test_registry_has_multiple_amd_cards(self):
        self.assertGreaterEqual(len(CARD_PROFILES), 10)

    def test_find_card_profile_matches_known_gpu(self):
        profile = find_card_profile("AMD Radeon RX 6650 XT")
        self.assertIsNotNone(profile)
        self.assertEqual(profile["name"], "RX 6650 XT")

    def test_find_card_profile_is_case_and_space_insensitive(self):
        self.assertIsNotNone(find_card_profile("amd radeon rx 7900 xtx"))
        self.assertIsNotNone(find_card_profile("AMD Radeon  RX 6800XT"))

    def test_find_card_profile_returns_none_for_unknown(self):
        self.assertIsNone(find_card_profile("AMD Radeon RX 1234 Unknown"))
        self.assertIsNone(find_card_profile(""))
        self.assertIsNone(find_card_profile(None))

    def test_resolve_card_known_6650_xt(self):
        card = resolve_card("AMD Radeon RX 6650 XT", 8192, 180)
        self.assertTrue(card["matched"])
        self.assertEqual(card["profile"], "RX 6650 XT")
        self.assertEqual(card["architecture"], "RDNA 2")
        self.assertEqual(card["vram_gb"], 8)
        self.assertEqual(card["board_power_w"], 180.0)
        # Known card uses its tuned envelope, not the generic one.
        self.assertNotEqual(card["safety"]["edge_target_c"], GENERIC_SAFETY["edge_target_c"])

    def test_resolve_card_known_high_end_7900_xtx(self):
        card = resolve_card("AMD Radeon RX 7900 XTX", 24576, 355)
        self.assertTrue(card["matched"])
        self.assertEqual(card["architecture"], "RDNA 3")
        self.assertEqual(card["vram_gb"], 24)
        self.assertEqual(card["board_power_w"], 355.0)

    def test_resolve_card_uses_driver_reported_values(self):
        # Driver-reported VRAM and board power override the registry defaults.
        card = resolve_card("AMD Radeon RX 6650 XT", 8192, 195.0)
        self.assertEqual(card["vram_gb"], 8)
        self.assertEqual(card["board_power_w"], 195.0)

    def test_resolve_card_unknown_uses_generic_fallback(self):
        card = resolve_card("AMD Radeon RX 9999 Something", 12288, 250)
        self.assertFalse(card["matched"])
        self.assertEqual(card["profile"], "generic")
        self.assertEqual(card["architecture"], "Unknown")
        # Generic envelope is conservative.
        self.assertEqual(card["safety"]["edge_target_c"], GENERIC_SAFETY["edge_target_c"])
        self.assertEqual(card["safety"]["power_limit_cap_pct"], GENERIC_SAFETY["power_limit_cap_pct"])
        # Driver-reported board power still used for display.
        self.assertEqual(card["board_power_w"], 250.0)
        self.assertTrue(card["safety"]["thermal_guard"])

    def test_resolve_card_unknown_without_power_uses_default(self):
        card = resolve_card("AMD Radeon RX Unknown Card")
        self.assertFalse(card["matched"])
        self.assertEqual(card["board_power_w"], 180.0)
        self.assertEqual(card["vram_gb"], 8)

    def test_generic_safety_is_a_copy(self):
        g = generic_safety()
        g["edge_target_c"] = 1.0
        self.assertNotEqual(generic_safety()["edge_target_c"], 1.0)

    def test_card_safety_for_name_convenience(self):
        safety = card_safety_for_name("AMD Radeon RX 6800 XT")
        self.assertIsInstance(safety, dict)
        self.assertIn("edge_limit_c", safety)
        # Unknown name returns the generic envelope.
        generic = card_safety_for_name("AMD Radeon RX Nope")
        self.assertEqual(generic["edge_target_c"], GENERIC_SAFETY["edge_target_c"])


class CardSafetyValidationTests(unittest.TestCase):
    def test_known_card_safety_is_valid(self):
        for profile in CARD_PROFILES:
            safety = validate_safety(profile["safety"])
            self.assertEqual(safety["edge_limit_c"], profile["safety"]["edge_limit_c"])

    def test_generic_safety_is_valid(self):
        safety = validate_safety(generic_safety())
        self.assertTrue(safety["thermal_guard"])

    def test_card_safety_keeps_target_below_limit(self):
        # Every card envelope must keep targets safely below hard limits.
        for profile in CARD_PROFILES:
            safety = profile["safety"]
            self.assertLess(safety["edge_target_c"], safety["edge_limit_c"] - 3)
            self.assertLess(safety["hotspot_target_c"], safety["hotspot_limit_c"] - 5)

    def test_generic_envelope_is_conservative(self):
        # Generic is at least as conservative as the reference default on
        # power and clock caps.
        self.assertLessEqual(
            GENERIC_SAFETY["power_limit_cap_pct"], DEFAULT_SAFETY["power_limit_cap_pct"]
        )
        self.assertLessEqual(
            GENERIC_SAFETY["max_clock_offset_pct"], DEFAULT_SAFETY["max_clock_offset_pct"]
        )


class CardPowerCapTests(unittest.TestCase):
    def test_power_cap_scales_with_board_power(self):
        safety = DEFAULT_SAFETY
        cap_6650 = estimated_power_cap_w(safety, 180)
        cap_7900 = estimated_power_cap_w(safety, 355)
        self.assertEqual(cap_6650, 198)
        # 355 * 1.10 = 390.5 -> rounds to 391 (floating-point round-half-up).
        self.assertEqual(cap_7900, 391)
        self.assertGreater(cap_7900, cap_6650)

    def test_power_cap_defaults_to_reference_card(self):
        # Without a board power, it falls back to the reference card value.
        self.assertEqual(estimated_power_cap_w(DEFAULT_SAFETY), 198)


if __name__ == "__main__":
    unittest.main()
