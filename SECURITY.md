# Security Policy

## Supported versions

| Version | Supported |
|---------|-----------|
| latest  | ✅        |

trialmap is in active development. Security fixes are applied to the current release only.

## Reporting a vulnerability

**Do not open a public GitHub issue for security vulnerabilities.**

Please report them via [GitHub private vulnerability reporting](https://github.com/robertkalapurackal/trialmap/security/advisories/new).

Include:
- A description of the vulnerability and its potential impact
- Steps to reproduce or a proof-of-concept (if applicable)
- Any suggested fix

You should receive an acknowledgement within 72 hours and a resolution plan within 14 days.

## Scope

trialmap is a **read-only API client**. It makes HTTP GET requests to public APIs
(ClinicalTrials.gov, ChEMBL, PubChem, openFDA, PubMed). It does not:

- write to any external service
- store credentials or PHI
- execute arbitrary code from remote sources

The SQLite cache on disk stores resolved drug names (public data) only.

## Note on data use

trialmap queries public research databases. It is not a medical device and is not
intended for clinical decision-making. Users are responsible for complying with
each upstream data source's terms of use and any applicable regulations in their
jurisdiction.
