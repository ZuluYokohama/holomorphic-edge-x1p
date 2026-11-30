# Historical UHF channel clearance

Each positive request asks for a regional plan after the U.S. broadcast auction cleared channels above 36. The FCC supplies both the actual old channel and a published new channel for each matched facility. The planner receives the old channels and the allowed lower-band channels. It must cover every facility, respect the full applicable published interference rules, and retune at most as many facilities as the historical plan. The withheld published assignment establishes that each positive request is feasible. [FCC closing notice, paragraph 69](https://docs.fcc.gov/public/attachments/DA-17-314A1_Rcd.pdf)

## Source and case construction

The technical-parameter workbook and phase table were released on April 13, 2017. Both come from the FCC's original static transition directory. The workbook uses `PC` for the pre-auction channel and `Ch` for the post-auction channel. Multiple sites can share a facility ID. The loader collapses duplicate site records only when their channels and state agree. The historical bandwidth restriction applies to previously UHF stations that remained in the UHF band. [Static transition files](https://data.fcc.gov/download/incentive-auctions/Transition_Files/) · [Agency explanation of the static release](https://docs.fcc.gov/public/attachments/DA-17-643A1.pdf)

The April workbook contains 2,050 unique facility records. Of these, 2,047 join to the FCC's November 2015 final domain and interference files. The matched post-auction assignments also agree with the June 2017 coverage baseline. Every joined assignment satisfies its original domain and all pairwise restrictions between matched stations. Of the 1,049 rows in the separate phase table, 987 join to technical records and nine disagree on old or new channel. The census identifies the nine and excludes them from the movable station sets. At the exterior boundary the checker uses the technical workbook and June coverage baseline, including where the phase table gives another post-auction channel. The results depend on that source choice. [FCC final constraints](https://www.govinfo.gov/content/pkg/FR-2015-11-20/html/2015-29792.htm) · [June coverage baseline](https://opendata.fcc.gov/Wireless/Post-Auction-Coverage-Baseline-2-0/42c8-wnh4)

For each regional request, exterior stations with a published post-auction channel stay on that channel. An exterior station missing a published assignment can take any channel in its FCC domain. A core station must be safe against those unknown assignments on its historical new channel. The loader and checker handle the complete source rules, including offsets of two channels in either direction. The selected cores contain zero retained two-channel-offset pairs between movable stations. Focused verifier tests exercise both signs. Region admission, the fixed exterior and the retune cap all use information available after the auction. The measured task is a retrospective reconstruction. Prospective dispatch performance, actual transition timing, measured interference and broadcaster costs require separate evidence.

Source selection excludes every mutable facility in the earlier 12-region qualification. Of its 168 facilities, 166 enter the final exclusion count and two meet earlier exclusion conditions. Across all technical records, the reasons in precedence order are three missing original domains, nine cross-file disagreements, 509 outside the UHF scope, 857 with an unresolved exterior conflict, and 166 in the earlier study. The remaining 506 facilities form the candidate state pools. The positive inputs do not use a candidate solver, a synthetic prior, or a generated failure.

Of 28 state pools with at least three facilities and one forced UHF exit, the benchmark keeps the largest pool and the largest number of other mutually compatible pools. Selection maximizes station coverage among equal-size sets of states. No FCC station pair connects movable facilities across selected states. Neighboring exterior stations may be shared and stay fixed. The resulting 15 state cohorts cover 295 facilities, including 91 forced exits. The sum of the historical retune caps is 119. These are subsamples of one national transition.

## Evaluation

Five states form development and ten form confirmation, with the 101-station Texas case in confirmation. Each state has one historical clearance request and one constructed negative control. The negative cap is one below the number of facilities whose old channel exceeds 36. Positive-only time to first verified plan and negative-control outcomes have separate denominators. All states and source-based exclusions are listed in the frozen census. No solver outcome contributes to a split, cap or admission decision. [Protocol](protocol.json) · [Census](census.json)

From the workspace root, the following commands reproduce the prepared development requests and run the source-level regression tests. The standard library handles this workload's inputs and checkers. The CPU controls use the separate [pinned runtime](../frequency_repack/requirements.lock).

```sh
python3 -B -m experiments.frequency_repack_historical.benchmark fetch
python3 -B -m experiments.frequency_repack_historical.benchmark census --out /tmp/fcc-historical-census.json
python3 -B -m experiments.frequency_repack_historical.benchmark prepare --split development --out /tmp/fcc-historical-development
python3 -B -m unittest experiments.frequency_repack_historical.test_historical
```

`build_cases(cache, split)` yields a source request and a separate oracle. Pass only `solver_input(case)` to a solver. That projection replaces public facility IDs with request-local indices and replaces experiment labels with content hashes. The historical answer is withheld at the engine API. The underlying records are public, so a party deliberately matching request structure to the source could recover information about the answer. The verifier independently checks the original FCC restrictions, exterior assignments, historical old channels, and cap.

## Source pins and notices

| Source file | SHA-256 |
| --- | --- |
| April 2017 Post_Auction_Paramters.xlsx | `1d970eea00a85fe72175aaea33413b822d0c09477e21e12ec7dfbb602812def7` |
| April 2017 Phase_Assignment_Closing_PN.csv | `2cb89015cefe3750fb0a007ee04268ad2bd7f488e00558febfd5f1bb57e386f1` |
| November 2015 final constraints ZIP | `9ce1a937b947fb784f12732f56fd2b2283dd02999174ba06955e1b3a96d9eb14` |
| June 2017 reference assignment CSV | `fa19063e8b9ee7062020371f24c7112d613069ee4d495479221705739f03da74` |

The FCC publishes the static April data as post-auction transition records. Its separate June coverage-baseline entry carries a Public Domain U.S. Government designation. The April files and final constraint ZIP include no file-level license notice. The experiment retains federal source attribution and file-specific provenance. [FCC static transition files](https://data.fcc.gov/download/incentive-auctions/Transition_Files/) · [FCC coverage metadata](https://opendata.fcc.gov/Wireless/Post-Auction-Coverage-Baseline-2-0/42c8-wnh4)
