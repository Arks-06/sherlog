from pydantic import BaseModel, Field, model_validator
from typing import List, Literal, Optional

class RootCause(BaseModel):
    service: str
    trigger: str

class Remediation(BaseModel):
    action: Literal["rollback", "restart", "scale", "config change", "escalate"] = Field(
        ..., description="High-level remediation category"
    )
    target: str = Field(..., description="Service or component to apply the remediation to")
    details: str = Field(..., description="Specific actionable remediation instructions")

class DeployEvent(BaseModel):
    deploy_id: str
    timestamp: str
    service_name: str
    version: str
    change_summary: str
    config_diff: dict = Field(default_factory=dict)

class FaultScenario(BaseModel):
    scenario_id: str
    split: Literal["dev", "held-out"]
    difficulty: Literal["easy", "medium", "hard"]
    fault_type: str
    root_cause: RootCause
    symptoms: List[str] = Field(default_factory=list, description="Observed incident symptoms across services")
    key_evidence: List[str] = Field(default_factory=list, description="Key telemetry evidence (metrics, traces, logs) pointing to root cause")
    correct_remediation: Remediation
    hard_negative_flag: bool = False
    insufficient_evidence_flag: bool = False

    @model_validator(mode="before")
    @classmethod
    def sync_symptoms_and_key_evidence(cls, data: any):
        if isinstance(data, dict):
            symptoms = data.get("symptoms", [])
            key_evidence = data.get("key_evidence", [])
            if not key_evidence and symptoms:
                data["key_evidence"] = list(symptoms)
            elif not symptoms and key_evidence:
                data["symptoms"] = list(key_evidence)
        return data

    @property
    def root_cause_service(self) -> str:
        return self.root_cause.service