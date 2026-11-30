# SI Console development journal — judge confidence and choice uncertainty

**Weekend:** Friday, November 27 to Sunday, November 29, 2026  
**Estimated effort allocation:** 13 hours total (3 + 2 + 8). This is a reconstructed estimate for the work described here, not a verified timer log.

## Friday night — 3 hours

I started by following a judge result through the project instead of jumping straight into changing the screen. I checked where the judge produced its confidence value, where the application recorded model calls, and what the monitor actually received.

The gap was pretty clear: the judge could return useful information, but the telemetry did not keep enough of it for the monitor to display. I also looked at the probability values returned by some decision backends. That gave me a way to show more than just a single confidence score.

## Saturday — 2 hours

I spent this block working out what would be useful to show and how to avoid making the number misleading. I settled on Shannon entropy as a measure of how spread out the choice probabilities are:

`H = -Σ pᵢ log₂(pᵢ)`

I normalized it against the maximum entropy for the number of options, so the monitor can show it as a percentage. A low percentage means the probability is concentrated on one choice; a high percentage means the options are more evenly weighted.

I also decided not to invent a value when a backend does not provide a complete probability distribution. In that case, the monitor should say the uncertainty is unavailable. Most importantly, this is just diagnostic information. It must not change GUARD, routing, tool execution, or the physical approval process.

## Sunday — 8 hours allocated

Sunday was more interrupted. I also participated in BizTech's competition, which took time away from the SI Console work and meant I got less finished than I had planned. I worked on the remaining items in shorter blocks rather than having one uninterrupted session.

The implementation work covered the SQLite telemetry fields and the upgrade path for older databases, connecting the judge result to those fields, and exposing the latest result through the UI snapshot. I also updated the monitor text in English and Chinese so it can show the uncertainty percentage when the data is available, and a clear unavailable message when it is not.

I added focused tests for even and uneven probability distributions, incomplete or invalid data, telemetry persistence, the UI snapshot, failed judge calls, and migration of an older database without losing its existing row. I updated the UI specification as well.

The changes are now on the GitHub branch `feat/judge-entropy-telemetry`. I left the existing `main` branch untouched so the changes can be reviewed before they are merged.

## What is working in the change

- Judge confidence and entropy have fields in telemetry.
- Existing SQLite databases gain nullable fields; existing records are kept.
- The UI snapshot exposes the latest valid judge result.
- The monitor has bilingual labels for choice uncertainty.
- Missing or malformed probability data is shown as unavailable, not as zero.
- The entropy value is display-only and does not alter any safety gate.

## What still needs checking

I have not run the full project test suite against a complete checkout, and I have not tested the database upgrade or monitor on the Raspberry Pi. Those are still the important follow-ups. The new tests are in the branch, but they should be run alongside the existing regression suite before merging.

## Time breakdown

| Day | Hours allocated | Main focus |
|---|---:|---|
| Friday night | 3 | Trace judge output, telemetry, and monitor data flow |
| Saturday | 2 | Research and choose an entropy measure; define safe handling of missing data |
| Sunday | 8 | Implement telemetry and UI wiring, add tests, update documentation; BizTech competition split up the day |
| **Total** | **13** | |

The Sunday figure is the remaining estimated effort allocation, not a claim that every planned check was completed. The competition was part of the reason the day was broken up and some follow-up work remains.


## A note after wrapping up the weekend

Looking back, I think the useful part of this change is that the monitor can now show a little more about *why* a decision might be uncertain, instead of making the confidence number do all the explaining. The entropy value gives another angle on the result, but it is only useful when the model actually returns a complete set of probabilities. I kept that limitation visible rather than filling in a number just to make the screen look complete.

The work is now pushed to `feat/judge-entropy-telemetry`, and I opened a draft pull request against `main` so the changes can be looked over before they are merged. I left `main` alone. The journal is part of the same branch, which keeps the development notes alongside the code they describe.

I did get the main implementation and the focused tests written up, but I don't want to call the whole thing finished yet. The full existing test suite still needs to be run against a complete checkout, and the migration and monitor need a proper check on the Raspberry Pi. Sunday was split up by the BizTech competition, so I had less uninterrupted time for those final checks than I would have liked.

For the next session, the sensible order is to run the new telemetry tests and the existing regression tests, review the UI in both languages, then try the database upgrade and live monitor on the Pi. After that, the pull request will be in a much better place for review.

