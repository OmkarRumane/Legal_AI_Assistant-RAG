"""Structured models for the clause-by-clause contract analysis pipeline."""

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field

from apps.api.models.common import LLMOutput, Severity
from apps.api.models.playbook import PlaybookFinding


class Clause(BaseModel):
    clause_id: str = Field(description="The contract's own clause number, such as 'C3' or 'C6.1', used for citations")
    heading: str = Field(
        description="Clause number/title as written, e.g. '7. Termination'"
    )
    text: str


class _CitedFinding(LLMOutput):
    clause_id: str = Field(
        description="Id of the clause this finding comes from, e.g. 'C3'"
    )
    excerpt: str = Field(
        description="Short exact quote (one sentence or less) copied verbatim from that clause"
    )


class RiskFinding(_CitedFinding):
    risk_type: str = Field(
        description="e.g. Liability, Termination, Ambiguity, Indemnity, IP"
    )
    risk_level: Severity
    explanation: str
    recommendation: str


class ObligationFinding(_CitedFinding):
    obligated_party: str
    obligation: str
    deadline: Optional[str] = None
    penalty: Optional[str] = None


class ComplianceFinding(_CitedFinding):
    regulation: str = Field(
        description="Law or regulation concerned, e.g. 'DPDP Act 2023'"
    )
    issue: str
    severity: Severity
    recommendation: str


class RiskFindings(LLMOutput):
    findings: list[RiskFinding] = Field(default_factory=list)


class ObligationFindings(LLMOutput):
    findings: list[ObligationFinding] = Field(default_factory=list)


class ComplianceFindings(LLMOutput):
    findings: list[ComplianceFinding] = Field(default_factory=list)


class Party(LLMOutput):
    name: str
    role: str = Field(
        description="Role in the contract, e.g. Client, Vendor, Employer, Licensor"
    )


class ContractProfile(LLMOutput):
    contract_type: str = Field(
        description="e.g. Master Services Agreement, NDA, Lease, Employment"
    )
    summary: str = Field(description="One sentence on what the contract is for")
    parties: list[Party] = Field(default_factory=list)
    governing_law: Optional[str] = Field(
        None, description="As stated in the text, else null"
    )
    jurisdiction: Optional[str] = Field(
        None, description="Courts or arbitration seat as stated in the text, else null"
    )
    effective_date: Optional[str] = None
    term: Optional[str] = Field(
        None, description="Duration / renewal as stated, else null"
    )


class MissingClause(LLMOutput):
    clause_name: str = Field(
        description="Standard clause that is absent, e.g. 'Force Majeure'"
    )
    importance: Severity
    why_it_matters: str
    suggested_wording: str = Field(
        description="Short starting point for a lawyer to adapt"
    )


class MissingClauses(LLMOutput):
    items: list[MissingClause] = Field(default_factory=list)


class ExecutiveSummary(LLMOutput):
    overall_risk: Severity
    summary: str = Field(
        description="5-8 sentence plain-English overview for a decision maker"
    )
    key_actions: list[str] = Field(
        default_factory=list,
        description="3-6 concrete next steps, most important first",
    )


class RejectedFinding(BaseModel):
    category: Literal[
        "risk", "obligation", "compliance", "missing_clause", "playbook", "question"
    ]
    clause_id: str
    excerpt: str
    reason: str


class ContractAnalysis(BaseModel):
    document_id: str
    filename: Optional[str] = None
    generated_at: datetime
    clause_numbering: int = Field(2, description="2: ids follow the contract's numbers")
    clause_count: int
    party: Optional[str] = Field(
        None, description="The side the review was written for, if the user said"
    )
    profile: Optional[ContractProfile] = None
    executive_summary: Optional[ExecutiveSummary] = None
    risks: list[RiskFinding]
    obligations: list[ObligationFinding]
    compliance: list[ComplianceFinding]
    missing_clauses: list[MissingClause] = Field(default_factory=list)
    checklist: Optional[str] = None
    playbook_name: Optional[str] = None
    playbook_key: Optional[str] = None
    playbook: list[PlaybookFinding] = Field(
        default_factory=list,
        description="Each applicable playbook rule and how the contract fares",
    )
    rejected: list[RejectedFinding] = Field(
        default_factory=list,
        description="Findings dropped by the verifier because their quote was not in the contract",
    )
    errors: list[str] = Field(default_factory=list)
