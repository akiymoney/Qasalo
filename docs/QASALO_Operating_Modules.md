# QASALO Operating Modules

Living operational knowledge base for QASALO land acquisitions and transactions.
This document separates business operating practices and rules from live CRM database records,
one-off deal exceptions, and chronological development/test logs.

---

## Module 00 — QASALO Operating Principles and Knowledge Hierarchy

- **Approval Status:** User-Approved Baseline / Core Operating Principles.
- **Source:** QASALO Land Flipping Operating Reference & Huntsville Workflow Baseline.

### Established Operating Practices
- Qalo acts as the primary operator of the CRM for ordinary workflows without requiring SQL or database consoles.
- All record reads and prepared writes go through authorized backend functions and tools; Qalo and the UI share the same backend functions with no separate AI write path.
- Consequential changes require explicit owner approval through the Confirm workflow and leave an audit trail.
- Numbers and calculations come from backend results or code—never model estimates.
- The Huntsville workflow represents approximately 99% of land deals and serves as the default operating baseline unless a documented exception or explicit user instruction applies.
- External sources (such as Jack Bosch or Retipster material) provide context only and do not automatically override the Huntsville baseline.

### Four-Tier Knowledge Hierarchy
1. **Operating Reference:** Land-investment modules, concepts, terminology, and source material.
2. **Primary Operating Reference:** The user's established Huntsville workflow and recurring business practices.
3. **Approved Qalo Procedures:** Versioned operational instructions explicitly authorized for Qalo to follow.
4. **Live CRM Records:** Current sellers, properties, contacts, notes, tasks, offers, and transaction records.

### Required Inputs and Information
- Distinguishing stored facts, derived results, missing information, and externally verified evidence.
- Explicit source tier when answering questions (operating reference vs. live CRM records vs. external sources).

### Evidence Required to Establish Completion
- Grounded tool/database outputs or explicitly authorized user approvals—never assumptions from workflow descriptions.

### What Must Never Be Inferred
- Never infer that an action occurred merely because a module or baseline describes it.
- Never represent an unapproved recommendation as an approved procedure.
- Never treat historical or sample records as universal rules or real-world activity when data is fictional sample data.
- Never silently overwrite the baseline with a one-off exception; when a deal deviates, record what differed, why it differed (if known), whether it is intended to become recurring practice, and whether the baseline procedure should be revised.

### Known Exceptions and Undocumented Details
- Full versioned procedure records and granular contract/closing terms remain documented incrementally as real operational workflows are tested.

---

## Module 01 — Market Research

- **Pipeline Stage:** Stage 1 — Market research (county selection and market validation).
- **Approval Status:** Basic retrieval capabilities demonstrated; full market-research process not yet complete.
- **Source:** QASALO Operating Reference & Huntsville Baseline (Step 1: Market selection).

### Established Operating Practices
- Search for suitable counties within roughly a two-hour drive of Houston (Huntsville baseline).
- Screen markets for apparent oversaturation using Zillow and other available market information to identify viable vacant-land opportunities (San Jacinto County stood out in the Huntsville example; note that Huntsville is in Walker County).
- Keep county research status (`Candidate`, `Researching`, `Approved`, `Rejected`) separate from property pipeline stages; changing one never changes the other.
- Pass both county and state when searching properties to prevent same-name county confusion.

### Required Inputs and Information
- County name, state, research status, acreage criteria (`acreage_min`, `acreage_max`), notes, and `distance_miles` (if populated).
- Live CRM property counts via `list_counties` (`parcels` = direct count linked through `county_id`) and `search_properties` (`total_matches` = filter match count, up to 15 rows returned).

### Actions and Decision Points
- Review candidate counties, parcel counts, and acreage bands before pursuing market validation or outreach.
- Draft/update county records through `add_county` and `update_county` via Confirm card when approved.

### Evidence Required to Establish Completion
- Verified county selection and market screening outside the CRM; for parcel counts and averages within CRM limits (15 or fewer matching rows with complete `acres` values), direct tool results.

### What Must Never Be Inferred
- Never treat `list_counties.parcels` and `search_properties.total_matches` as identical or interchangeable.
- Never claim an exact full-set average when more than 15 properties match or when `acres` values are missing (no pagination exists).
- Never convert `distance_miles` into driving time or set a mileage threshold for drive time without verified routing evidence.
- Keep separate: (1) field exists, (2) value is populated, (3) origin and measurement method are known, and (4) value is verified for the intended question (an unlabelled `distance_miles` number is not established as distance from Houston, road distance, or straight-line distance).
- Never treat a missing county record or empty field as zero, verified, or outside a radius.

### Known Exceptions and Undocumented Details
- County Discovery automation is dormant/parked and not wired into the live app; CSV acreage rules remain untested.
- Origin city, measurement method, and driving time are not stored in county records.

---

## Module 02 — Seller Outreach

- **Pipeline Stage:** Stage 2 — Seller outreach (contacting owners).
- **Approval Status:** Core read, write, retrieval, and task-lifecycle mechanics demonstrated; further operational workflow testing ongoing.
- **Source:** QASALO Operating Reference & Huntsville Baseline (Steps 2–5: Owner-list acquisition, cleaning, direct-mail campaign, and initial responses).

### Established Operating Practices
- Obtain free county landowner lists where available rather than purchasing lists by default.
- Clean owner lists (historically taking ~2 days; lists generally have at least 200 unique owner names): deduplicate to one mailing row per owner for direct mail while preserving multi-parcel visibility and keeping all associated parcels intact in underlying records (the letter asks whether the owner has other parcels they might want to sell).
- Send cleaned lists to REI Print for campaign preparation and proofs; review and approve proofs before mailing (mail generally goes out within ~1 week after proof approval). The owner retains campaign approval authority.
- Track outreach notes and follow-up tasks per seller and/or property using `record_note`, `create_task`, `complete_task`, `get_history`, and `list_tasks` through the Confirm workflow.

### Required Inputs and Information
- Seller record fields (`id`, `name`, `added`, `responded`, `last_response`, `note`, `properties`), contact details via `show_contacts` (`phone`, `email`, `mailing_address`), activity notes, and task records (`id`, `title`, `due`, `done`, `seller_id`, `property_id`).

### Actions and Decision Points
- Identify which owners need outreach, which have been contacted, which have responded (historically by email or phone ~1–2 weeks after mailing, as an observation rather than a guaranteed deadline), which responses need follow-up, which sellers own multiple parcels, and which contact details are missing.
- Distinguish outreach/response states conceptually: not responded, responded, interested, negotiating, accepted offer, and declined (temporary/qualified vs. permanent).

### Evidence Required to Establish Completion
- For tasks: explicit `list_tasks` lookup (by `task_id` or `include_done=true`) confirming `done` status—never infer completion solely from absence in open tasks.
- For notes and history: retrieved activity/note records and explicit source attribution.

### What Must Never Be Inferred
- Never infer permanent rejection from silence, lack of follow-up, or temporary phrasing such as `"Declined for now"`.
- Never treat the Boolean `responded` flag or free-text notes as a complete structured lifecycle enum or structured filter.
- Never treat a missing contact field in a result as proof that no such contact information exists outside that view, or treat seeded sample data as real seller activity.
- Never silently alter date anomalies (such as a `last_response` date preceding a CRM `added` date); report both accurately.
- Never claim automated email, phone, or direct-mail sending exists in Qalo.

### Known Exceptions and Undocumented Details
- No structured seller lifecycle enum column is currently verified in the seller schema.
- `get_history` may not always return a seller ID on every retrieved note, and completed-task lookups do not return a completion date.

---

## Module 03 — Lead Processing and Offers

- **Pipeline Stage:** Stage 3 — Lead processing and offers (screening, responses, offers).
- **Approval Status:** Core negotiation, offer/counteroffer, acceptance, and `Negotiating` -> `Under Contract` state-separation tests demonstrated.
- **Source:** QASALO Operating Reference & Huntsville Baseline (Steps 5–7 & 10: Responses/negotiation, contacting interested sellers to make offers, and DocuSign purchase agreements).

### Established Operating Practices
- Communicate with responding sellers, screen leads, and make offers on properties pursued.
- When an offer is accepted, send a purchase agreement through DocuSign for seller signature.
- Keep stored property `asking` price distinct from offer amounts, counteroffers, and agreed acquisition prices.
- Prepare consequential record updates (`record_note`, `create_task`, `update_property`) via Confirm cards and verify results with read-only checks.

### Required Inputs and Information
- Property record (`id`, `apn`, `county`, `state`, `acres`, `status`, `asking`, `updated`, `owner`), seller summary/notes, interaction history (`get_history`), and follow-up tasks (`list_tasks`).

### Actions and Decision Points
- Distinguish: offer made, offer pending/awaiting response, counteroffer requested vs. counteroffer received, offer accepted (verbal/informal or written), purchase agreement sent via DocuSign, and purchase agreement signed/executed.
- Transition a property to `Under Contract` only when supported by explicit evidence of contract execution/agreement per workflow rules, without altering `asking` price unless explicitly instructed.

### Evidence Required to Establish Completion
- Explicit recorded note/history evidence for offers, counters, acceptance, or signed agreements, and verified property `status` from `search_properties` / property retrieval.

### What Must Never Be Inferred
- Never equate `Negotiating` with offer acceptance or an executed contract.
- Never equate asking for a written offer or awaiting a counteroffer with having sent an offer or received a counteroffer.
- Never treat a property's `Under Contract` pipeline stage by itself as proof that a purchase agreement is signed, that acquisition closing has occurred, or that title has transferred.
- Never overwrite a property's stored `asking` price with an offer or negotiated acquisition price unless explicitly requested.
- Never claim Qalo can independently make offers or sign contracts.

### Known Exceptions and Undocumented Details
- Acquisition price formulas, offer calculations, contingency templates, and specific contract terms are not established in the reference baseline.

---

## Module 04 — Due Diligence

- **Pipeline Stage:** Stage 4 — Due diligence (research after acceptance, before taking title).
- **Approval Status:** Property inspection, access/gate-code logging, title/easement review, and due-diligence-to-closing boundary tests demonstrated.
- **Source:** QASALO Operating Reference & Huntsville Baseline (Steps 6–7: Property research, physical visits, and due diligence).

### Established Operating Practices
- Research promising/under-contract properties online (including title history, legal and physical access, property location/address, nearby demand, and other relevant facts) and physically visit properties of interest.
- Track property access details, access rules, gate codes, and research/title findings cleanly in notes/records while keeping verified facts distinct from pending items.

### Required Inputs and Information
- Stored parcel fields (`id`, `apn`, `county`, `state`, `acres`, `status`, `asking`, `updated`, `owner`) and interaction history (`get_history`).

### Actions and Decision Points
- Separate physical site access (e.g., road type, gate code) from legal access (e.g., recorded/deeded easement or right-of-way).
- Separate title commitment receipt and clearance (e.g., no liens/defects) from due-diligence sign-off and from owner closing authorization.

### Evidence Required to Establish Completion
- Explicit due-diligence findings recorded in history/notes (access verification, title commitment/lien clearance) prior to treating due diligence as cleared.

### What Must Never Be Inferred
- Never assume legal access exists merely because a road appears on a map or because physical access/entry is possible.
- Never infer clear title or title commitment clearance from parcel acreage, APN, or `Under Contract` status.
- Never treat due-diligence clearance as completed acquisition closing or title transfer.
- Never claim a street address, gate code, legal access status, or title status is stored when the property tool schema does not expose those fields.

### Known Exceptions and Undocumented Details
- The property tool schema does not expose dedicated fields for street address, legal access, gate codes, or title reports; exact title-check checklists, survey requirements, and title-commitment details are not fully documented.

---

## Module 05 — Acquisition Closing

- **Pipeline Stage:** Stage 5 — Acquisition closing (taking title).
- **Approval Status:** Boundary rules established; full closing/funding execution workflows remain to be tested.
- **Source:** QASALO Operating Reference & Huntsville Baseline (Steps 9–10 & 13–14: Buyer/seller agreements to title, double-close/transactional funding, and separate closing tracking).

### Established Operating Practices
- Coordinate closing and funding arrangements through a title company; in the Huntsville baseline double-close model, provide both seller-side and buyer-side purchase agreements to the title company and use transactional funding to fund the acquisition and pay the seller at closing.
- Track acquisition closing as a distinct milestone separate from resale closing and net profit.

### Required Inputs and Information
- Executed seller-side agreement status, buyer-side agreement status (when applicable), title-company coordination notes/tasks, and verified property status/history.

### Actions and Decision Points
- Distinguish: seller contract signed, buyer contract signed, transaction submitted to title, acquisition closing completed (taking title), resale closing completed, and net profit realized.
- Obtain explicit owner approval before consequential actions or record updates.

### Evidence Required to Establish Completion
- Explicit confirmation/record of acquisition closing and title transfer—never contract signing or pipeline stage alone.

### What Must Never Be Inferred
- Never treat a signed seller purchase agreement or buyer purchase agreement—or both contracts signed—as a completed acquisition or completed transaction.
- Never infer transactional funding approval, funding costs, deed recording, or closing completion without explicit recorded evidence.
- Never claim Qalo can authorize funding or close transactions independently.

### Known Exceptions and Undocumented Details
- Specific transactional funding providers, funding costs/terms, deed recording mechanics, closing sequence, and settlement figures are not established in the baseline reference.

---

## Module 06 — Resale Marketing

- **Pipeline Stage:** Stage 6 — Resale marketing (pricing, listing, finding buyers).
- **Approval Status:** Marketing-while-under-contract vs. ownership/authority boundary rules established; live resale workflow testing pending.
- **Source:** QASALO Operating Reference & Huntsville Baseline (Steps 8 & 11: Marketing after seller signature before title transfer).

### Established Operating Practices
- In the Huntsville baseline, properties have historically been marketed after the seller signs the purchase agreement and before confirmed title transfer, using channels such as Facebook, other marketing channels, or a real estate agent where permitted.
- Keep contract/marketing status distinct from legal ownership and closing status.

### Required Inputs and Information
- Property record (`status`, `asking`, `owner`, `updated`), interaction history (`get_history`), and transaction/contract context.

### Actions and Decision Points
- Verify that marketing while under contract is permitted by the contract terms, disclosure rules, and applicable legal terms for the specific deal before treating authority as established.

### Evidence Required to Establish Completion
- Explicit recorded facts for listing/marketing activity and verified contract/legal terms for the transaction.

### What Must Never Be Inferred
- Never infer legal title or completed acquisition closing from `Listed` status, marketing notes, or pre-closing marketing activity.
- Never assume marketing rights, contract assignability/marketing permissions, or disclosure compliance without transaction-specific evidence.

### Known Exceptions and Undocumented Details
- Specific contract marketing clauses, state/local disclosure rules, and channel-specific terms vary by transaction and are not generalized as automatic permissions.

---

## Module 07 — Buyer Handling and Sale Closing

- **Pipeline Stage:** Stage 7 — Buyer handling and sale closing (buyer follow-up through closing).
- **Approval Status:** Baseline milestones and non-inference boundaries defined; live buyer/resale closing tests pending.
- **Source:** QASALO Operating Reference & Huntsville Baseline (Steps 9–10 & 12–14: Buyer purchase agreement, double-close coordination, and resale closing).

### Established Operating Practices
- Execute a separate buyer-side purchase agreement when a buyer is found, keeping buyer identity, offer terms, and buyer agreement separate from the seller-side transaction.
- Provide both seller-side and buyer-side agreements to the title company and track resale closing and net profit separately from acquisition closing.
- Keep seller financing, tax treatment, and scaling outside the first cycle unless explicitly scoped and approved.

### Required Inputs and Information
- Seller-side and buyer-side agreement details, title company coordination status, and acquisition vs. resale closing status.

### Actions and Decision Points
- Track buyer follow-up through closing while keeping each closing event (`Acquisition closing completed`, `Resale closing completed`, `Net profit realized`) distinct.

### Evidence Required to Establish Completion
- Explicit recorded evidence of buyer agreement execution, resale closing completion, and realized settlement/profit figures.

### What Must Never Be Inferred
- Never merge the buyer-side transaction with the seller-side agreement or treat a signed buyer contract as a closed resale.
- Never treat a transaction as complete merely because both seller and buyer contracts are signed.
- Never estimate or infer net profit, closing dates, or resale completion without recorded evidence.

### Known Exceptions and Undocumented Details
- Buyer terms, title company closing sequence, final settlement figures, and net profit remain transaction-specific and are not stored in dedicated structured fields in the current CRM toolset.
