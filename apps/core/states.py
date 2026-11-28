TRANSITIONS = {
    "PENDING_LOCK": {"LOCKED", "FAILED_LOCK"},
    "LOCKED": {"UNLOCKED_CONVERTING", "CLAWED_BACK"},
    "UNLOCKED_CONVERTING": {"READY_TO_CLAIM", "LOCKED", "FAILED_RELEASE", "CLAWED_BACK"},
    "READY_TO_CLAIM": {"CLAIMED_TO_BANK"},
}


def transition_tranche(tranche, new_status):
    allowed = TRANSITIONS.get(tranche.status, set())
    if new_status not in allowed:
        raise ValueError(f"Invalid tranche transition: {tranche.status} -> {new_status}")
    tranche.status = new_status
