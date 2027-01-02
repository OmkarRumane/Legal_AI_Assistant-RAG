# Evaluation results

Run on 2026-12-29, Groq free tier, `openai/gpt-oss-120b`, one run per contract. Contracts and
answer keys are not reviewed by a lawyer.

## The 8 drafted contracts

| Measure | Score |
|---|---|
| Planted risks found | 31 of 32 |
| Compliance points found | 6 of 7 |
| Missing clauses found | 8 of 10 |
| Playbook statuses correct (services only) | 22 of 24 |
| Risk findings on the 4 mostly fair contracts | 10 |

## Misses

- `lease_onesided`: compulsory registration was not raised as a compliance point.
- `services_onesided`: missing Warranties and Force majeure were not reported.
- `services_onesided`: termination for convenience was `not_addressed`; the Term clause forbids it.
- `services_balanced`: IP ownership was `needs_review` because the model's quote was not found.
- `employment_onesided`: salary forfeiture counts as missed, but the model did describe it under
  the termination finding with a different quote. This is a scorer limit.

## False alarms

The fair contracts drew 10 risk findings. Several on `services_balanced` argue the supplier's
side (uncapped indemnity, client may terminate without a fee), although the playbook is written
for the customer. The review is not told which party the user is.

## Not finished

The sample services agreement hit the rate limit: risks, obligations, compliance, summary and
part of the playbook did not run.

## Choosing your side, 2027-01-02

Risk findings on the mostly fair contracts, same code, one run each, without and with a side.

| Contract | Side | No side | With side |
|---|---|---|---|
| nda_balanced | Copperleaf Labs | 3 (3 Medium) | 3 (2 Medium, 1 Low) |
| employment_balanced | Employee | 0 | 0 |
| lease_balanced | Licensee | 1 (1 Medium) | 2 (2 Low) |
| services_balanced | Client | not run | not run |
| Total | | 4 | 5 |

The count did not fall. Severity did: Medium findings went from 4 to 2. Three contracts and one
run each are too few to call that an effect.

Not measured: `services_balanced`, which drew the most false alarms before, and whether planted
risks are still found on the one-sided contracts. Both stopped at Groq's rate limit.
