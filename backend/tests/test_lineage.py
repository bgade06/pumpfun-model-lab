from pumpfun_intelligence.ingestion.lineage import KNOWN_CEX, extract_funder

WALLET = "TargetWa11etXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXX"
FUNDER = "FunderWa11etXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXX"


def _tx(instructions, account_keys=None, inner=None):
    return {
        "transaction": {
            "message": {
                "instructions": instructions,
                "accountKeys": account_keys or [],
            }
        },
        "meta": {"innerInstructions": inner or []},
    }


def test_extract_funder_from_system_transfer() -> None:
    tx = _tx(
        [
            {
                "parsed": {
                    "type": "transfer",
                    "info": {"source": FUNDER, "destination": WALLET, "lamports": 5},
                }
            }
        ]
    )
    assert extract_funder(tx, WALLET) == FUNDER


def test_extract_funder_from_create_account() -> None:
    tx = _tx(
        [
            {
                "parsed": {
                    "type": "createAccount",
                    "info": {"fundingAccount": FUNDER, "newAccount": WALLET},
                }
            }
        ]
    )
    assert extract_funder(tx, WALLET) == FUNDER


def test_extract_funder_from_inner_instructions() -> None:
    tx = _tx(
        [],
        inner=[
            {
                "instructions": [
                    {
                        "parsed": {
                            "type": "transfer",
                            "info": {"source": FUNDER, "destination": WALLET},
                        }
                    }
                ]
            }
        ],
    )
    assert extract_funder(tx, WALLET) == FUNDER


def test_extract_funder_falls_back_to_fee_payer() -> None:
    tx = _tx([], account_keys=[{"pubkey": FUNDER}, {"pubkey": WALLET}])
    assert extract_funder(tx, WALLET) == FUNDER


def test_extract_funder_never_returns_the_wallet_itself() -> None:
    tx = _tx([], account_keys=[{"pubkey": WALLET}])
    assert extract_funder(tx, WALLET) is None


def test_transfer_to_other_wallet_ignored() -> None:
    tx = _tx(
        [
            {
                "parsed": {
                    "type": "transfer",
                    "info": {"source": FUNDER, "destination": "SomeoneE1se"},
                }
            }
        ]
    )
    assert extract_funder(tx, WALLET) is None


def test_known_cex_set_is_nonempty() -> None:
    assert len(KNOWN_CEX) >= 5
