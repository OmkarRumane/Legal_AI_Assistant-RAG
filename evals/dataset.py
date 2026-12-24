"""Made-up contracts and questions with known answers, for scoring retrieval and answers.

Each contract is long enough to be answered through retrieval rather than sent in full.
A question maps to the heading that answers it; None means the contract does not say.
"""

from dataclasses import dataclass

_FILLER = [
    "The parties shall act reasonably and in good faith in giving effect to this clause.",
    "Any variation of this clause is effective only if made in writing and signed by both parties.",
    "A failure or delay in exercising a right under this clause is not a waiver of that right.",
    "Each party shall bear its own costs of complying with this clause unless stated otherwise.",
    "The obligations in this clause are in addition to those implied by applicable law.",
    "Records relating to this clause shall be kept accurately and produced on reasonable request.",
    "If any part of this clause is held invalid, the remaining parts continue in full force.",
    "References to writing in this clause include email sent to the addresses on record.",
    "Nothing in this clause creates a partnership, joint venture or agency between the parties.",
    "Headings are for convenience only and do not affect how this clause is read.",
]


@dataclass(frozen=True)
class Question:
    text: str
    heading: str | None


@dataclass(frozen=True)
class Contract:
    name: str
    clauses: list[tuple[str, str]]
    questions: list[Question]

    def text(self) -> str:
        parts = [f"{self.name.upper()} between the first party and the second party."]
        for number, (heading, body) in enumerate(self.clauses, 1):
            filler = " ".join(
                _FILLER[(number * 3 + i) % len(_FILLER)] for i in range(5)
            )
            parts.append(f"{number}. {heading}\n{body} {filler}")
        return "\n\n".join(parts)


SERVICES = Contract(
    "Software services agreement",
    [
        (
            "Definitions",
            "Deliverables means the software, documentation and reports listed in a statement of work. Business Day means a day other than a Saturday, Sunday or public holiday in Pune.",
        ),
        (
            "Scope of Services",
            "The Vendor shall design, build and deploy the billing platform described in Statement of Work 1.",
        ),
        (
            "Delivery Schedule",
            "The first release is due within 90 days of the effective date and the final release within 180 days.",
        ),
        (
            "Acceptance Testing",
            "The Client has 10 Business Days to test each release. A release not rejected in writing within that period is deemed accepted.",
        ),
        (
            "Fees",
            "The total fee is INR 48,00,000, payable in four milestone instalments.",
        ),
        (
            "Invoicing and Payment",
            "Invoices are payable within 45 days of receipt. Overdue sums carry simple interest at 12% per annum.",
        ),
        (
            "Taxes",
            "Fees exclude GST, which the Vendor shall show separately. The Client may deduct tax at source and shall issue certificates.",
        ),
        (
            "Change Requests",
            "A change to scope takes effect only when both parties sign a change order stating the effect on fee and dates.",
        ),
        (
            "Key Personnel",
            "The Vendor shall not remove the named project lead or architect for the first six months without the Client's consent.",
        ),
        (
            "Warranties",
            "The Vendor warrants that Deliverables will perform materially as specified for 120 days after acceptance and will fix defects free of charge.",
        ),
        (
            "Service Levels",
            "The hosted platform shall be available 99.5% of each calendar month. Each missed 0.5% earns a credit of 5% of that month's support fee.",
        ),
        (
            "Intellectual Property",
            "All rights in the Deliverables vest in the Client on payment. The Vendor keeps its pre-existing tools and licenses them perpetually to the Client.",
        ),
        (
            "Confidentiality",
            "Each party shall protect the other's confidential information and use it only for this Agreement, for three years after it ends.",
        ),
        (
            "Personal Data",
            "The Vendor processes personal data only on the Client's instructions and shall report a breach within 6 hours of discovery.",
        ),
        (
            "Indemnity",
            "The Vendor shall indemnify the Client against third party claims that the Deliverables infringe intellectual property rights.",
        ),
        (
            "Limitation of Liability",
            "Each party's total liability is capped at the fees paid in the preceding 12 months, except for breach of confidentiality or data protection.",
        ),
        (
            "Termination for Convenience",
            "The Client may end this Agreement on 30 days' written notice, paying for work done up to the termination date.",
        ),
        (
            "Termination for Cause",
            "Either party may terminate if the other commits a material breach and does not cure it within 15 days of notice.",
        ),
        (
            "Exit Assistance",
            "For 60 days after termination the Vendor shall help move the platform and data to a replacement supplier at its standard day rates.",
        ),
        (
            "Non-Solicitation",
            "Neither party shall recruit the other's staff working on this Agreement for 12 months after it ends.",
        ),
        (
            "Dispute Resolution",
            "Disputes go to a sole arbitrator under the Arbitration and Conciliation Act 1996, seated in Pune.",
        ),
        ("Governing Law", "This Agreement is governed by the laws of India."),
    ],
    [
        Question("How long do we have to test a release?", "Acceptance Testing"),
        Question("What is the total price of the project?", "Fees"),
        Question(
            "What interest applies if we pay an invoice late?", "Invoicing and Payment"
        ),
        Question(
            "Can the supplier swap out the architect halfway through month three?",
            "Key Personnel",
        ),
        Question(
            "If bugs show up after we sign off, who pays to fix them?", "Warranties"
        ),
        Question("What do we get if the system keeps going down?", "Service Levels"),
        Question("Who ends up owning the code?", "Intellectual Property"),
        Question("How quickly must we be told about a data leak?", "Personal Data"),
        Question(
            "Someone sues us claiming the software copies their patent. Who covers it?",
            "Indemnity",
        ),
        Question(
            "What is the most either side can be made to pay in damages?",
            "Limitation of Liability",
        ),
        Question(
            "Can we walk away even if the vendor has done nothing wrong?",
            "Termination for Convenience",
        ),
        Question("May we hire their developers after the project?", "Non-Solicitation"),
        Question("Where would an arbitration take place?", "Dispute Resolution"),
        Question("Does the vendor have to carry cyber insurance?", None),
        Question("Is there a bonus for delivering early?", None),
    ],
)

LEASE = Contract(
    "Commercial lease deed",
    [
        (
            "Premises",
            "The Lessor lets to the Lessee the third floor of Orion Tower measuring 6,200 square feet with eight car parking bays.",
        ),
        ("Term", "The lease runs for nine years from 1 April 2026."),
        (
            "Lock-in Period",
            "Neither party may end the lease during the first thirty six months.",
        ),
        (
            "Rent",
            "Monthly rent is INR 5,58,000, payable in advance by the seventh day of each month.",
        ),
        ("Rent Escalation", "Rent rises by 15% on completion of every three years."),
        (
            "Security Deposit",
            "The Lessee shall deposit six months' rent, refundable without interest within 30 days of handing back the premises.",
        ),
        (
            "Maintenance Charges",
            "Common area maintenance is charged at INR 14 per square foot each month, payable to the building society.",
        ),
        (
            "Utilities",
            "Electricity and water are billed on actual meter readings and paid by the Lessee.",
        ),
        (
            "Permitted Use",
            "The premises may be used only as an office for information technology services.",
        ),
        (
            "Alterations",
            "The Lessee may install partitions and cabling but shall not alter structural walls without written approval.",
        ),
        (
            "Repairs",
            "The Lessor repairs the roof, structure and lifts. The Lessee repairs internal fittings, fair wear and tear excepted.",
        ),
        (
            "Subletting",
            "The Lessee shall not sublet or share the premises except with its group companies on prior notice.",
        ),
        (
            "Inspection",
            "The Lessor may enter on 24 hours' notice to inspect or repair, and without notice in an emergency.",
        ),
        (
            "Insurance",
            "The Lessor insures the building. The Lessee insures its equipment and holds public liability cover.",
        ),
        (
            "Fire and Destruction",
            "If the premises become unusable through fire or natural calamity, rent is suspended until they are restored.",
        ),
        (
            "Signage",
            "The Lessee may display its name in the lobby directory and on one facade panel at no extra charge.",
        ),
        (
            "Termination for Default",
            "The Lessor may end the lease if rent remains unpaid for two consecutive months after a fifteen day notice.",
        ),
        (
            "Holding Over",
            "A Lessee who stays beyond the term pays double rent for the period of unauthorised occupation.",
        ),
        (
            "Stamp Duty and Registration",
            "Stamp duty and registration fees are shared equally.",
        ),
        ("Jurisdiction", "Courts at Bengaluru have exclusive jurisdiction."),
    ],
    [
        Question("How big is the office space?", "Premises"),
        Question("Can we move out after two years?", "Lock-in Period"),
        Question("By what date must rent be paid each month?", "Rent"),
        Question("How much more will we be paying in year four?", "Rent Escalation"),
        Question("When do we get our deposit back?", "Security Deposit"),
        Question("Who fixes a broken elevator?", "Repairs"),
        Question("Can we let another startup use a few of our desks?", "Subletting"),
        Question("Can the owner walk in unannounced?", "Inspection"),
        Question("Do we still pay if the building burns down?", "Fire and Destruction"),
        Question(
            "What happens if we do not leave when the lease ends?", "Holding Over"
        ),
        Question(
            "Who pays the cost of registering this deed?", "Stamp Duty and Registration"
        ),
        Question("Are pets allowed in the office?", None),
        Question("Does the lease give us a right to buy the floor?", None),
    ],
)

EMPLOYMENT = Contract(
    "Employment agreement",
    [
        (
            "Position",
            "The Employee joins as Senior Data Engineer reporting to the Head of Platform.",
        ),
        (
            "Commencement and Probation",
            "Employment starts on 5 January 2026 with a probation of six months, extendable once by three months.",
        ),
        (
            "Place of Work",
            "The base location is Hyderabad. The Employee may work remotely two days a week.",
        ),
        (
            "Working Hours",
            "Normal hours are 40 a week, Monday to Friday, with no overtime pay.",
        ),
        (
            "Remuneration",
            "Annual cost to company is INR 32,00,000, reviewed each April.",
        ),
        (
            "Variable Pay",
            "A target bonus of 10% of fixed pay depends on company and individual performance and is not guaranteed.",
        ),
        (
            "Benefits",
            "The Employee receives group health cover for self, spouse and two children, provident fund and gratuity.",
        ),
        (
            "Leave",
            "The Employee has 24 days of earned leave and 12 days of sick leave each year. Up to 30 unused earned days carry forward.",
        ),
        (
            "Expenses",
            "Business expenses are reimbursed against receipts submitted within 30 days.",
        ),
        (
            "Company Property",
            "Laptops and access cards remain company property and must be returned on the last working day.",
        ),
        (
            "Intellectual Property",
            "Inventions and code created in the course of employment belong to the Company.",
        ),
        (
            "Confidential Information",
            "The Employee shall not disclose trade secrets during or after employment.",
        ),
        (
            "Outside Activities",
            "The Employee shall not take up other paid work without written permission.",
        ),
        (
            "Notice Period",
            "After probation either side may end employment with 60 days' notice or pay in lieu. During probation the notice is 15 days.",
        ),
        (
            "Dismissal for Misconduct",
            "The Company may dismiss without notice for fraud, harassment or serious misconduct after an inquiry.",
        ),
        (
            "Restrictive Covenants",
            "For six months after leaving, the Employee shall not solicit clients they dealt with in the last year.",
        ),
        (
            "Training Bond",
            "If the Employee resigns within 12 months of a sponsored certification, the fee is repaid pro rata.",
        ),
        (
            "Grievances",
            "Complaints are raised first with the manager and then with the grievance committee, which responds within 30 days.",
        ),
        ("Retirement", "The retirement age is 60 years."),
        (
            "Governing Law",
            "Indian law applies and courts at Hyderabad have jurisdiction.",
        ),
    ],
    [
        Question("How long is the trial period?", "Commencement and Probation"),
        Question("Can I work from home?", "Place of Work"),
        Question("Will I be paid extra for working late?", "Working Hours"),
        Question("Is the yearly bonus assured?", "Variable Pay"),
        Question("Are my kids covered for medical treatment?", "Benefits"),
        Question("What happens to holidays I do not take?", "Leave"),
        Question("Can I freelance on weekends?", "Outside Activities"),
        Question(
            "If I quit after confirmation, how much warning must I give?",
            "Notice Period",
        ),
        Question("Can they fire me on the spot?", "Dismissal for Misconduct"),
        Question(
            "Can I take my old clients with me to a new firm?", "Restrictive Covenants"
        ),
        Question(
            "Do I owe money if I leave soon after the company paid for my course?",
            "Training Bond",
        ),
        Question("Will I receive stock options?", None),
        Question("Is relocation assistance offered?", None),
    ],
)

CONTRACTS = [SERVICES, LEASE, EMPLOYMENT]
