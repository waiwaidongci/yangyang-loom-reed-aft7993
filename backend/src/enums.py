from enum import StrEnum


class Role(StrEnum):
    ANALYST = "analyst"
    REVIEWER = "reviewer"
    READER = "reader"


class RunState(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class Verdict(StrEnum):
    APPROVE = "approve"
    REJECT = "reject"


class CredentialState(StrEnum):
    ISSUED = "issued"
    AWAITING_RECHECK = "awaiting_recheck"
    SIGNED = "signed"
    RETURNED = "returned"
