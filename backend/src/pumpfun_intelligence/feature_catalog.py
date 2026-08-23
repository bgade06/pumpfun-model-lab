"""Versioned feature definitions exposed to experiment authors.

The catalog is the contract between ingestion/feature generation, model training,
the API, and the Streamlit experiment builder. A feature must not be selectable
until its point-in-time semantics and source limitations are documented here.
"""

from dataclasses import asdict, dataclass
from typing import Any, Literal, Optional

FEATURE_CATALOG_VERSION = "feature_catalog_v2"
FEATURE_SCHEMA_VERSION = "causal_features_v1"
LEGACY_FEATURE_SNAPSHOT_SCHEMA_VERSION = "token_features_v1"
STRUCTURAL_ROW_VERSION = "structural_v0"
ENRICHED_ROW_VERSION = "enriched_v1"
FEATURE_ROW_VERSIONS = (STRUCTURAL_ROW_VERSION, ENRICHED_ROW_VERSION)
FEATURE_WINDOWS = (5, 15, 30, 60, 300)


@dataclass(frozen=True)
class FeatureDefinition:
    key: str
    label: str
    description: str
    value_type: Literal["number", "boolean"]
    source: str
    minimum_observation_seconds: int
    nullable: bool = False
    unit: Optional[str] = None
    caveat: Optional[str] = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


FEATURE_DEFINITIONS = (
    FeatureDefinition(
        key="creator_prior_launches",
        label="Creator prior launches",
        description="Launches from the same creator observed before this token.",
        value_type="number",
        source="PumpPortal token lifecycle history",
        minimum_observation_seconds=0,
        nullable=True,
        unit="launches",
        caveat=(
            "Counts only locally observed history; null when the launch omitted creator identity."
        ),
    ),
    FeatureDefinition(
        key="creator_prior_graduates",
        label="Creator prior graduations",
        description="Prior creator launches known to have graduated by the snapshot time.",
        value_type="number",
        source="PumpPortal token lifecycle history",
        minimum_observation_seconds=0,
        nullable=True,
        unit="tokens",
        caveat=(
            "Counts only locally observed history; null when the launch omitted creator identity."
        ),
    ),
    FeatureDefinition(
        key="initial_market_cap_sol",
        label="Initial market cap",
        description="SOL-denominated market-cap estimate recorded with the launch.",
        value_type="number",
        source="PumpPortal launch event",
        minimum_observation_seconds=0,
        nullable=True,
        unit="SOL",
        caveat="A provider-derived fixed-supply estimate, not an executable quote.",
    ),
    FeatureDefinition(
        key="data_completeness",
        label="Data completeness",
        description="Fraction of expected signal groups present at the snapshot.",
        value_type="number",
        source="Derived feature pipeline",
        minimum_observation_seconds=5,
        unit="fraction",
        caveat="Measures signal presence, not provider-feed continuity or canonical completeness.",
    ),
    FeatureDefinition(
        key="trade_count",
        label="Trade count",
        description="Observed buy and sell events through the snapshot.",
        value_type="number",
        source="Solana RPC or PumpPortal trades",
        minimum_observation_seconds=5,
        unit="trades",
        caveat="Feed gaps or selective subscriptions can undercount observed trades.",
    ),
    FeatureDefinition(
        key="buy_count",
        label="Buy count",
        description="Observed buy events through the snapshot.",
        value_type="number",
        source="Solana RPC or PumpPortal trades",
        minimum_observation_seconds=5,
        unit="trades",
        caveat="Feed gaps or selective subscriptions can undercount observed buys.",
    ),
    FeatureDefinition(
        key="sell_count",
        label="Sell count",
        description="Observed sell events through the snapshot.",
        value_type="number",
        source="Solana RPC or PumpPortal trades",
        minimum_observation_seconds=5,
        unit="trades",
        caveat="Feed gaps or selective subscriptions can undercount observed sells.",
    ),
    FeatureDefinition(
        key="net_sol_flow",
        label="Net SOL flow",
        description="Observed buy SOL less observed sell SOL through the snapshot.",
        value_type="number",
        source="Solana RPC or PumpPortal trades",
        minimum_observation_seconds=5,
        unit="SOL",
        caveat="Feed gaps can omit flow and can bias its direction.",
    ),
    FeatureDefinition(
        key="sol_volume",
        label="SOL volume",
        description="Total observed absolute SOL turnover through the snapshot.",
        value_type="number",
        source="Solana RPC or PumpPortal trades",
        minimum_observation_seconds=5,
        unit="SOL",
        caveat="Feed gaps or selective subscriptions can undercount observed volume.",
    ),
    FeatureDefinition(
        key="unique_wallets",
        label="Unique wallets",
        description="Distinct wallets present in observed trades through the snapshot.",
        value_type="number",
        source="Solana RPC or PumpPortal trades",
        minimum_observation_seconds=5,
        unit="wallets",
        caveat="Feed gaps or selective subscriptions can undercount observed wallets.",
    ),
    FeatureDefinition(
        key="estimated_holders",
        label="Estimated observed holders",
        description="Observed wallets whose net token flow remains positive.",
        value_type="number",
        source="Derived from observed trades",
        minimum_observation_seconds=5,
        unit="wallets",
        caveat=("Not an SPL ownership snapshot; transfers and missed trades are absent."),
    ),
    FeatureDefinition(
        key="top_holder_share",
        label="Top observed-wallet share",
        description=(
            "Largest positive observed token balance divided by all positive observed balances."
        ),
        value_type="number",
        source="Derived from observed trades",
        minimum_observation_seconds=5,
        nullable=True,
        unit="fraction",
        caveat="Observed-flow concentration only; transfers and missed trades are absent.",
    ),
    FeatureDefinition(
        key="latest_market_cap_sol",
        label="Latest market cap",
        description="Latest SOL-denominated market-cap estimate at the snapshot.",
        value_type="number",
        source="Solana RPC or PumpPortal trades",
        minimum_observation_seconds=5,
        nullable=True,
        unit="SOL",
        caveat="The latest value is only as current as the captured trade feed.",
    ),
    FeatureDefinition(
        key="market_cap_growth",
        label="Market-cap multiple",
        description="Latest market-cap estimate divided by the launch estimate.",
        value_type="number",
        source="Derived from launch and trade events",
        minimum_observation_seconds=5,
        nullable=True,
        unit="multiple",
        caveat="The numerator is only as current as the captured trade feed.",
    ),
    FeatureDefinition(
        key="latest_bonding_curve_progress",
        label="Bonding-curve progress",
        description="Latest estimated fraction of the Pump.fun curve completed.",
        value_type="number",
        source="Decoded Pump.fun trade reserves",
        minimum_observation_seconds=5,
        nullable=True,
        unit="fraction",
        caveat="Depends on the decoded reserve layout and the latest captured trade.",
    ),
    FeatureDefinition(
        key="metadata_present",
        label="Metadata URI present",
        description="Whether the launch supplied a metadata URI.",
        value_type="boolean",
        source="PumpPortal launch event",
        minimum_observation_seconds=0,
    ),
    FeatureDefinition(
        key="name_present",
        label="Name present",
        description="Whether the launch supplied a non-empty token name.",
        value_type="boolean",
        source="PumpPortal launch event",
        minimum_observation_seconds=0,
    ),
    FeatureDefinition(
        key="symbol_present",
        label="Symbol present",
        description="Whether the launch supplied a non-empty token symbol.",
        value_type="boolean",
        source="PumpPortal launch event",
        minimum_observation_seconds=0,
    ),
    FeatureDefinition(
        key="creator_sold",
        label="Creator sold",
        description="Whether an observed sell through the snapshot came from the creator wallet.",
        value_type="boolean",
        source="Derived from launch identity and observed trades",
        minimum_observation_seconds=5,
        caveat="False can mean no observed sale or incomplete trade capture.",
    ),
)

FEATURES_BY_KEY = {definition.key: definition for definition in FEATURE_DEFINITIONS}
NUMERIC_FEATURE_KEYS = tuple(
    definition.key for definition in FEATURE_DEFINITIONS if definition.value_type == "number"
)
BOOL_FEATURE_KEYS = tuple(
    definition.key for definition in FEATURE_DEFINITIONS if definition.value_type == "boolean"
)
FEATURE_NAMES = NUMERIC_FEATURE_KEYS + BOOL_FEATURE_KEYS
