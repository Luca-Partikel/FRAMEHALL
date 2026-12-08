# ADR-0013: License and trademark

- Status: Accepted, subject to the owner's legal review
- Date: 2026-12-08
- Owner: Project owner

## Decision

- Code is licensed under the GNU Affero General Public License v3. The
  repository contains the unmodified license text in `LICENSE`. Project
  metadata uses the SPDX identifier `AGPL-3.0-or-later` provisionally; the
  choice between `-only` and `-or-later` is part of the legal review.
- AGPL section 13 means that anyone running a modified FRAMEHALL for users
  over a network must offer those users the corresponding source. Unmodified
  self-hosting and private modifications without network users carry no such
  duty.
- The FRAMEHALL name and logo are not licensed by the AGPL; a trademark policy
  will be published separately.
- Third-party dependencies must have licenses compatible with AGPL-3.0;
  CI license scanning is planned (Security workstream).

## Consequences

Contributions are accepted under the project license (inbound = outbound);
no CLA is introduced at this stage. This ADR is not legal advice.
