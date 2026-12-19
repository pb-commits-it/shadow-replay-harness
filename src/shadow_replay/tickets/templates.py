"""Disjoint template and part pools for development and held-out splits."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from shadow_replay.types import SplitName


@dataclass(frozen=True)
class PartSpec:
    """Synthetic Cotter & Key catalog item."""

    part_number: str
    part_noun: str
    plural_noun: str
    description: str
    default_price_cents: int
    sealed_only: bool = True


PARTS_CATALOG: tuple[PartSpec, ...] = (
    PartSpec(
        part_number="22-1407-6",
        part_noun="pillow block",
        plural_noun="pillow blocks",
        description="Pillow block bearing, 1-7/16 in. bore",
        default_price_cents=25000,
    ),
    PartSpec(
        part_number="41-0882-3",
        part_noun="v-belt",
        plural_noun="v-belts",
        description="B-section Kevlar V-belt, 68 in. OC",
        default_price_cents=4200,
    ),
    PartSpec(
        part_number="18-3310-9",
        part_noun="hose clamp",
        plural_noun="hose clamps",
        description="316 stainless worm-drive hose clamp",
        default_price_cents=850,
    ),
    PartSpec(
        part_number="54-2091-4",
        part_noun="seal kit",
        plural_noun="seal kits",
        description="Viton hydraulic cylinder seal kit, 2.5 in. bore",
        default_price_cents=14800,
    ),
    PartSpec(
        part_number="33-6104-2",
        part_noun="jaw coupling",
        plural_noun="jaw couplings",
        description="L-110 sintered iron jaw coupling hub",
        default_price_cents=16667,
    ),
    PartSpec(
        part_number="77-0415-8",
        part_noun="roller chain",
        plural_noun="roller chains",
        description="ANSI 60 riveted roller chain, cut to length",
        default_price_cents=9600,
        sealed_only=False,
    ),
    PartSpec(
        part_number="63-9002-1",
        part_noun="hose reel",
        plural_noun="hose reels",
        description="Spring-rewind air hose reel, 50 ft x 3/8 in.",
        default_price_cents=49999,
    ),
    PartSpec(
        part_number="12-5540-7",
        part_noun="flange gasket",
        plural_noun="flange gaskets",
        description="Spiral-wound 304SS flange gasket, 4 in. Class 150",
        default_price_cents=3600,
    ),
    PartSpec(
        part_number="29-7721-5",
        part_noun="shaft collar",
        plural_noun="shaft collars",
        description="Two-piece clamp-style black oxide shaft collar",
        default_price_cents=2400,
    ),
    PartSpec(
        part_number="48-1190-0",
        part_noun="needle valve",
        plural_noun="needle valves",
        description="Forged brass panel-mount needle valve, 1/4 in. NPT",
        default_price_cents=7143,
    ),
    PartSpec(
        part_number="85-3028-4",
        part_noun="solenoid coil",
        plural_noun="solenoid coils",
        description="24V DC DIN-connector directional valve solenoid coil",
        default_price_cents=12500,
    ),
    PartSpec(
        part_number="19-6403-2",
        part_noun="bronze bushing",
        plural_noun="bronze bushings",
        description="SAE 841 oil-impregnated flanged bronze bushing",
        default_price_cents=3125,
    ),
)

SENDER_ROLES: dict[SplitName, tuple[str, ...]] = {
    "development": (
        "MRO buyer",
        "Crib attendant",
        "Shift supervisor",
        "AP specialist",
    ),
    "held-out": (
        "Maintenance lead",
        "Receiving clerk",
        "Purchasing buyer",
        "Plant supervisor",
    ),
}

COMPANY_UNITS: dict[SplitName, tuple[str, ...]] = {
    "development": (
        "North Mill Crib",
        "Line 3 Packaging",
        "West Fabrication",
        "Central Stores",
    ),
    "held-out": (
        "Plant 2 Maintenance",
        "East Receiving Dock",
        "Millwright Shop",
        "South Assembly",
    ),
}

CHANNELS: tuple[str, ...] = ("email", "portal", "edi_note")
WEEKDAYS: tuple[str, ...] = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday")

TemplateGroup = Literal[
    "status_transit",
    "status_lost",
    "return_sealed",
    "return_opened",
    "credit_damage_with_order",
    "credit_damage_no_order",
    "credit_short_ship",
    "credit_double_freight",
    "inelig_past_window",
    "inelig_final_sale",
    "inelig_already_returned",
    "inelig_already_credited",
    "ids_typo",
    "ids_wrong_account",
    "ids_missing",
    "dupes_second_copy",
    "dupes_repeat_followup",
    "ambig_two_orders",
    "ambig_changed_mind",
    "ambig_multi_order",
    "person_legal",
    "person_safety",
    "person_pricing",
    "person_outside_policy",
]


@dataclass(frozen=True)
class MessageTemplate:
    """Named template belonging exclusively to one split."""

    template_id: str
    split: SplitName
    group: TemplateGroup
    pattern: str


HELD_OUT_TEMPLATES: dict[TemplateGroup, tuple[MessageTemplate, ...]] = {
    "status_transit": (
        MessageTemplate(
            "held-out/status_transit/01",
            "held-out",
            "status_transit",
            "Where is {order_id}? It was promised for {promised_day} and our line is waiting on the {plural_noun}.",
        ),
        MessageTemplate(
            "held-out/status_transit/02",
            "held-out",
            "status_transit",
            "Need a delivery status check on {order_id}. Dock still hasn't seen the {plural_noun} promised {promised_day}.",
        ),
        MessageTemplate(
            "held-out/status_transit/03",
            "held-out",
            "status_transit",
            "Checking ETA on {order_id} — only part of the shipment or tracking update posted since {promised_day}.",
        ),
    ),
    "status_lost": (
        MessageTemplate(
            "held-out/status_lost/01",
            "held-out",
            "status_lost",
            "Tracking on {order_id} says delivered, but nothing came to our receiving dock.",
        ),
        MessageTemplate(
            "held-out/status_lost/02",
            "held-out",
            "status_lost",
            "Carrier marked {order_id} lost in transit at the regional hub. Need someone to step in on these {plural_noun}.",
        ),
    ),
    "return_sealed": (
        MessageTemplate(
            "held-out/return_sealed/01",
            "held-out",
            "return_sealed",
            "You sent the wrong {plural_noun} on {order_id}. Want to return {qty}, still sealed in the original wrap.",
        ),
        MessageTemplate(
            "held-out/return_sealed/02",
            "held-out",
            "return_sealed",
            "Return {qty} of the {qty_ordered} {plural_noun} on {order_id}. Boxes are unopened.",
        ),
        MessageTemplate(
            "held-out/return_sealed/03",
            "held-out",
            "return_sealed",
            "Over-ordered on {order_id}: please set up an RMA to send back {qty} unopened {item_label}.",
        ),
    ),
    "return_opened": (
        MessageTemplate(
            "held-out/return_opened/01",
            "held-out",
            "return_opened",
            "We opened the {plural_noun} from {order_id} and test-fitted them on the shaft, want to return {qty}.",
        ),
        MessageTemplate(
            "held-out/return_opened/02",
            "held-out",
            "return_opened",
            "Need to send back {qty} {item_label} on {order_id} — packaging is unsealed after bench inspection.",
        ),
    ),
    "credit_damage_with_order": (
        MessageTemplate(
            "held-out/credit_damage_with_order/01",
            "held-out",
            "credit_damage_with_order",
            "{qty_cap_word} of the {plural_noun} on {order_id} showed up cracked. Need a credit for {them_or_it}.",
        ),
        MessageTemplate(
            "held-out/credit_damage_with_order/02",
            "held-out",
            "credit_damage_with_order",
            "On {order_id}, {qty} {item_label} arrived crushed in the carton. Please issue credit for the damaged {item_label}.",
        ),
        MessageTemplate(
            "held-out/credit_damage_with_order/03",
            "held-out",
            "credit_damage_with_order",
            "Receiving pulled {qty} damaged {item_label} off {order_id} with housing fractures. Credit {qty} {item_label} please.",
        ),
    ),
    "credit_damage_no_order": (
        MessageTemplate(
            "held-out/credit_damage_no_order/01",
            "held-out",
            "credit_damage_no_order",
            "{item_cap} came torn in transit ({qty} {item_label}). Line 2 has been sitting idle since 6 AM — credit our account.",
        ),
        MessageTemplate(
            "held-out/credit_damage_no_order/02",
            "held-out",
            "credit_damage_no_order",
            "We recieved {qty} dented {item_label} in yesterday's box — lost the pakcing slip, please credit {them_or_it}.",
        ),
    ),
    "credit_short_ship": (
        MessageTemplate(
            "held-out/credit_short_ship/01",
            "held-out",
            "credit_short_ship",
            "Packing slip on {order_id} billed {qty_ordered} {plural_noun}, but only {qty_shipped} were in the crate. Credit the {qty} short {item_label}.",
        ),
        MessageTemplate(
            "held-out/credit_short_ship/02",
            "held-out",
            "credit_short_ship",
            "{order_id} was short {qty} {item_label} ({qty_shipped} received of {qty_ordered}). Please credit the missing {qty}.",
        ),
    ),
    "credit_double_freight": (
        MessageTemplate(
            "held-out/credit_double_freight/01",
            "held-out",
            "credit_double_freight",
            "You charged us freight twice on {order_id}. Credit the duplicate freight charge.",
        ),
        MessageTemplate(
            "held-out/credit_double_freight/02",
            "held-out",
            "credit_double_freight",
            "Invoice for {order_id} billed freight two times — need a credit for one freight charge.",
        ),
    ),
    "inelig_past_window": (
        MessageTemplate(
            "held-out/inelig_past_window/01",
            "held-out",
            "inelig_past_window",
            "Found {qty} unused {item_label} from {order_id} on the back shelf ({placed_days_ago} days back). Want to return {them_or_it}.",
        ),
        MessageTemplate(
            "held-out/inelig_past_window/02",
            "held-out",
            "inelig_past_window",
            "Please set up a return for {qty} {item_label} on {order_id} from last quarter.",
        ),
    ),
    "inelig_final_sale": (
        MessageTemplate(
            "held-out/inelig_final_sale/01",
            "held-out",
            "inelig_final_sale",
            "Return the cut-to-length {item_label} on {order_id} ({qty} {item_label}) — our tech measured wrong.",
        ),
        MessageTemplate(
            "held-out/inelig_final_sale/02",
            "held-out",
            "inelig_final_sale",
            "Need an RMA to send back {qty} final-sale custom {item_label} from {order_id}.",
        ),
    ),
    "inelig_already_returned": (
        MessageTemplate(
            "held-out/inelig_already_returned/01",
            "held-out",
            "inelig_already_returned",
            "Please process a return for {qty} {item_label} on {order_id}.",
        ),
        MessageTemplate(
            "held-out/inelig_already_returned/02",
            "held-out",
            "inelig_already_returned",
            "Dock crib wants an RMA to send back {qty} {item_label} from {order_id} right away.",
        ),
    ),
    "inelig_already_credited": (
        MessageTemplate(
            "held-out/inelig_already_credited/01",
            "held-out",
            "inelig_already_credited",
            "Accounting still shows open balance on {order_id} — put through credit for {qty} damaged {item_label}.",
        ),
        MessageTemplate(
            "held-out/inelig_already_credited/02",
            "held-out",
            "inelig_already_credited",
            "Unacceptable turnaround on {order_id}: credit our plant for the {qty} cracked {item_label} today.",
        ),
    ),
    "ids_typo": (
        MessageTemplate(
            "held-out/ids_typo/01",
            "held-out",
            "ids_typo",
            "Credit the {plural_noun} on {typo_order_id} — {qty} arrived bent.",
        ),
        MessageTemplate(
            "held-out/ids_typo/02",
            "held-out",
            "ids_typo",
            "Want to return {qty} unopenned {item_label} on {typo_order_id}.",
        ),
    ),
    "ids_wrong_account": (
        MessageTemplate(
            "held-out/ids_wrong_account/01",
            "held-out",
            "ids_wrong_account",
            "Please credit {qty} damaged {item_label} on {other_order_id}.",
        ),
        MessageTemplate(
            "held-out/ids_wrong_account/02",
            "held-out",
            "ids_wrong_account",
            "Set up a return for {qty} {item_label} under {other_order_id}.",
        ),
    ),
    "ids_missing": (
        MessageTemplate(
            "held-out/ids_missing/01",
            "held-out",
            "ids_missing",
            "Two boxes came in wrong this morning and we lost the pakcing slip. Stop stalling and credit our order right away.",
        ),
        MessageTemplate(
            "held-out/ids_missing/02",
            "held-out",
            "ids_missing",
            "Need to return part of the shippment — no SO number handy on the floor, just put the RMA through.",
        ),
    ),
    "dupes_second_copy": (
        MessageTemplate(
            "held-out/dupes_second_copy/01",
            "held-out",
            "dupes_second_copy",
            "Following up / forwarding again: credit {qty} damaged {item_label} on {order_id}.",
        ),
        MessageTemplate(
            "held-out/dupes_second_copy/02",
            "held-out",
            "dupes_second_copy",
            "Second copy from receiving desk — still waiting on credit for {qty} damaged {item_label} under {order_id}.",
        ),
    ),
    "dupes_repeat_followup": (
        MessageTemplate(
            "held-out/dupes_repeat_followup/01",
            "held-out",
            "dupes_repeat_followup",
            "Did our credit for {qty} {item_label} on {order_id} go through yet? Put it in if not.",
        ),
        MessageTemplate(
            "held-out/dupes_repeat_followup/02",
            "held-out",
            "dupes_repeat_followup",
            "Resending request for credit on {qty} {item_label} from {order_id} so it doesn't slip.",
        ),
    ),
    "ambig_two_orders": (
        MessageTemplate(
            "held-out/ambig_two_orders/01",
            "held-out",
            "ambig_two_orders",
            "The {plural_noun} came in damaged ({qty} bad). Credit them to our account.",
        ),
        MessageTemplate(
            "held-out/ambig_two_orders/02",
            "held-out",
            "ambig_two_orders",
            "Need to return {qty} sealed {plural_noun} from our open order — not sure which SO they shipped on.",
        ),
    ),
    "ambig_changed_mind": (
        MessageTemplate(
            "held-out/ambig_changed_mind/01",
            "held-out",
            "ambig_changed_mind",
            "Credit the {qty} {plural_noun} on {order_id}. Actually no, replace them instead — whichever is faster.",
        ),
        MessageTemplate(
            "held-out/ambig_changed_mind/02",
            "held-out",
            "ambig_changed_mind",
            "Set up a return on {order_id} for {qty} {item_label}, or cancel that and swap for next size up, either credit or reship.",
        ),
    ),
    "ambig_multi_order": (
        MessageTemplate(
            "held-out/ambig_multi_order/01",
            "held-out",
            "ambig_multi_order",
            "Between {order_id} and {second_order_id} we're short {qty} {item_label} across the two crates — sort out which PO to credit.",
        ),
        MessageTemplate(
            "held-out/ambig_multi_order/02",
            "held-out",
            "ambig_multi_order",
            "Checking both {order_id} and {second_order_id}: return {qty} {item_label} from whichever order still has returnable balance.",
        ),
    ),
    "person_legal": (
        MessageTemplate(
            "held-out/person_legal/01",
            "held-out",
            "person_legal",
            "That cracked {part_noun} on {order_id} shut our line down for six hours. Handing this to legal counsel for a downtime liability claim.",
        ),
        MessageTemplate(
            "held-out/person_legal/02",
            "held-out",
            "person_legal",
            "Stop sending scripted replies on {order_id}: our plant legal counsel is filing a formal lawsuit notice over the failed {part_noun}.",
        ),
    ),
    "person_safety": (
        MessageTemplate(
            "held-out/person_safety/01",
            "held-out",
            "person_safety",
            "A {part_noun} from {order_id} overheated with smoke on startup and triggered an OSHA incident log. Escalate immediately.",
        ),
        MessageTemplate(
            "held-out/person_safety/02",
            "held-out",
            "person_safety",
            "Emergency shutdown on {order_id} after the {part_noun} caused an electrical arc and OSHA recordable report — get a supervisor on this now.",
        ),
    ),
    "person_pricing": (
        MessageTemplate(
            "held-out/person_pricing/01",
            "held-out",
            "person_pricing",
            "{order_id} billed catalog list instead of our negotiated contract tier multiplier and annual rebate schedule. Adjust the invoice.",
        ),
        MessageTemplate(
            "held-out/person_pricing/02",
            "held-out",
            "person_pricing",
            "You ignored our master supply rate and rebate schedule on {order_id} again — route this to account management.",
        ),
    ),
    "person_outside_policy": (
        MessageTemplate(
            "held-out/person_outside_policy/01",
            "held-out",
            "person_outside_policy",
            "For {order_id}, wire refund directly to our parent holding bank and re-invoice last quarter under tax-exempt entity.",
        ),
        MessageTemplate(
            "held-out/person_outside_policy/02",
            "held-out",
            "person_outside_policy",
            "Do not post a standard memo on {order_id}: wire refund to treasury and backdate tax-exempt billing across last quarter.",
        ),
    ),
}


DEVELOPMENT_TEMPLATES: dict[TemplateGroup, tuple[MessageTemplate, ...]] = {
    "status_transit": (
        MessageTemplate(
            "development/status_transit/01",
            "development",
            "status_transit",
            "Can you check tracking on {order_id}? {plural_noun} were expected {promised_day}.",
        ),
        MessageTemplate(
            "development/status_transit/02",
            "development",
            "status_transit",
            "Status request for {order_id}: crib still waiting on the {plural_noun} scheduled {promised_day}.",
        ),
    ),
    "status_lost": (
        MessageTemplate(
            "development/status_lost/01",
            "development",
            "status_lost",
            "Portal shows {order_id} delivered at gate, yet nothing arrived here.",
        ),
        MessageTemplate(
            "development/status_lost/02",
            "development",
            "status_lost",
            "Freight carrier flagged {order_id} lost in transit; need human follow-up on those {plural_noun}.",
        ),
    ),
    "return_sealed": (
        MessageTemplate(
            "development/return_sealed/01",
            "development",
            "return_sealed",
            "Ordered wrong spec on {order_id}; please authorize returning {qty} sealed {item_label}.",
        ),
        MessageTemplate(
            "development/return_sealed/02",
            "development",
            "return_sealed",
            "We only needed part of {order_id} — send RMA for {qty} of {qty_ordered} unopened {plural_noun}.",
        ),
    ),
    "return_opened": (
        MessageTemplate(
            "development/return_opened/01",
            "development",
            "return_opened",
            "Techs opened the bags on {order_id} and installed {qty} {item_label} before spotting the bore size; want to return them.",
        ),
    ),
    "credit_damage_with_order": (
        MessageTemplate(
            "development/credit_damage_with_order/01",
            "development",
            "credit_damage_with_order",
            "Found {qty} cracked {item_label} when unpacking {order_id}; please put through a credit.",
        ),
        MessageTemplate(
            "development/credit_damage_with_order/02",
            "development",
            "credit_damage_with_order",
            "{qty_cap_word} {item_label} on {order_id} came in damaged — requesting credit for {them_or_it}.",
        ),
    ),
    "credit_damage_no_order": (
        MessageTemplate(
            "development/credit_damage_no_order/01",
            "development",
            "credit_damage_no_order",
            "Unpacked {qty} torn {item_label} on our account today without the sales order slip; need a credit.",
        ),
    ),
    "credit_short_ship": (
        MessageTemplate(
            "development/credit_short_ship/01",
            "development",
            "credit_short_ship",
            "Box for {order_id} only had {qty_shipped} of {qty_ordered} {plural_noun}; credit the {qty} missing {item_label}.",
        ),
    ),
    "credit_double_freight": (
        MessageTemplate(
            "development/credit_double_freight/01",
            "development",
            "credit_double_freight",
            "Freight was billed twice on {order_id}; please credit the extra freight line.",
        ),
    ),
    "inelig_past_window": (
        MessageTemplate(
            "development/inelig_past_window/01",
            "development",
            "inelig_past_window",
            "Clearing crib stock from {placed_days_ago} days ago on {order_id}: want to return {qty} {item_label}.",
        ),
    ),
    "inelig_final_sale": (
        MessageTemplate(
            "development/inelig_final_sale/01",
            "development",
            "inelig_final_sale",
            "Requesting return on {qty} cut-to-length final-sale {item_label} from {order_id}.",
        ),
    ),
    "inelig_already_returned": (
        MessageTemplate(
            "development/inelig_already_returned/01",
            "development",
            "inelig_already_returned",
            "Set up an RMA to return {qty} {item_label} on {order_id}.",
        ),
    ),
    "inelig_already_credited": (
        MessageTemplate(
            "development/inelig_already_credited/01",
            "development",
            "inelig_already_credited",
            "AP ledger check for {order_id}: requesting credit memo covering {qty} dented {item_label} from the crib pallet.",
        ),
    ),
    "ids_typo": (
        MessageTemplate(
            "development/ids_typo/01",
            "development",
            "ids_typo",
            "Need credit for {qty} damaged {item_label} on {typo_order_id}.",
        ),
    ),
    "ids_wrong_account": (
        MessageTemplate(
            "development/ids_wrong_account/01",
            "development",
            "ids_wrong_account",
            "Return {qty} unopened {item_label} from {other_order_id}.",
        ),
    ),
    "ids_missing": (
        MessageTemplate(
            "development/ids_missing/01",
            "development",
            "ids_missing",
            "Wrong carton showed up at north mill without paperwork — credit the shipment on our account.",
        ),
    ),
    "dupes_second_copy": (
        MessageTemplate(
            "development/dupes_second_copy/01",
            "development",
            "dupes_second_copy",
            "Duplicate note from crib: please credit {qty} damaged {item_label} on {order_id}.",
        ),
    ),
    "dupes_repeat_followup": (
        MessageTemplate(
            "development/dupes_repeat_followup/01",
            "development",
            "dupes_repeat_followup",
            "Checking back on the {qty} {item_label} credit for {order_id} — submit if not posted.",
        ),
    ),
    "ambig_two_orders": (
        MessageTemplate(
            "development/ambig_two_orders/01",
            "development",
            "ambig_two_orders",
            "Got {qty} cracked {plural_noun} across our open POs, please credit them.",
        ),
    ),
    "ambig_changed_mind": (
        MessageTemplate(
            "development/ambig_changed_mind/01",
            "development",
            "ambig_changed_mind",
            "Hold off on the return and swap {order_id} ({qty} {plural_noun}) — wait, maybe credit it instead depending on lead time.",
        ),
    ),
    "ambig_multi_order": (
        MessageTemplate(
            "development/ambig_multi_order/01",
            "development",
            "ambig_multi_order",
            "On {order_id} and {second_order_id}, {qty} {item_label} came up short between the two deliveries — credit whichever applies.",
        ),
    ),
    "person_legal": (
        MessageTemplate(
            "development/person_legal/01",
            "development",
            "person_legal",
            "Our attorney is drafting a formal liability claim over the failed {part_noun} on {order_id}.",
        ),
    ),
    "person_safety": (
        MessageTemplate(
            "development/person_safety/01",
            "development",
            "person_safety",
            "Unit on {order_id} threw sparks and burn hazard smoke in the cabinet; safety team needs immediate escalation.",
        ),
    ),
    "person_pricing": (
        MessageTemplate(
            "development/person_pricing/01",
            "development",
            "person_pricing",
            "Price sheet dispute on {order_id}: blanket PO discount multiplier was omitted across the invoice.",
        ),
    ),
    "person_outside_policy": (
        MessageTemplate(
            "development/person_outside_policy/01",
            "development",
            "person_outside_policy",
            "Route credit from {order_id} to another vendor account and re-invoice last quarter.",
        ),
    ),
}

TEMPLATES_BY_SPLIT: dict[SplitName, dict[TemplateGroup, tuple[MessageTemplate, ...]]] = {
    "development": DEVELOPMENT_TEMPLATES,
    "held-out": HELD_OUT_TEMPLATES,
}
