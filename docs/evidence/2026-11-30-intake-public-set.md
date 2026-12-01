# Public intake set read, refused or left without a layout, 2026-11-30

What fermPlot makes of each file that `backend/scripts/intake_public_set.jsonl` lists. For
each workbook sheet, the profile comes from `backend/scripts/intake_public_workbooks.jsonl`.
The set now holds 21 files. File 21 is new: the ambr 250 workbook of Zenodo record 5846028 (CC BY 4.0).

Run on the tree of `727d19867` on Sophie's laptop (macOS, 12 cores, Python 3.13.11), from the
repository root:

    make intake-public-set

The command downloaded or reused each file, checked its size and SHA-256, and exited 0.
The 20 files before this one gave the same rows at `541461d50`.

## Outcome per file

**Read**: the plain CSV parser reads the file, or the proposer reads it with no question.
A committed profile that reads one of its sheets also counts. **Refused**: each path that
reaches the file stops with a refusal, and the table gives that code. **No layout**:
nothing reads the file and no committed profile exists for it. For these files the
proposer asks questions, or no sheet holds a time column.

| File | Outcome | Why |
| --- | --- | --- |
| 01 Vi-CELL BLU CSV | no layout | The proposer asks about 16 identifier columns and a series. |
| 02 Vi-CELL XR xlsx | refused `timestamp_format_invalid` | Cell E7 holds a time outside strict ISO-8601. |
| 03 Vi-CELL XR txt | refused `layout_not_tabular` | No header row. |
| 04 Nova FLEX2 CSV | no layout | The proposer asks four kinds of question. |
| 05 Cedex Bio HT txt | refused `layout_not_tabular` | No header row. |
| 06 Cedex HiRes CSV | no layout | The proposer asks three kinds of question. |
| 07 NucleoView CSV | refused `layout_not_tabular` | No header row. |
| 08 DASGIP xlsx | read | Four vessels, 58157 records each. |
| 09 Chi.Bio CSV | no layout | The proposer asks the elapsed unit and about 32 identifier columns. |
| 10 Xylitol fed-batch xlsx | refused `time_missing` | Every culture sheet holds a reading without a time. |
| 11 BioLector xlsx | refused `layout_sheet_transposed` | The table runs down the sheet. |
| 12 BioLector XT ZIP | refused `layout_not_tabular` | A ZIP archive, not a table. |
| 13 Growth Profiler xlsx | refused `layout_header_repeated` | Six tables share one header. |
| 14 Pioreactor CSV | read | The plain CSV parser reads 32832 records. |
| 15 Infors Labfors xlsx | read | Online, offline and meta sheets. |
| 16 Dryad fermenter ZIP | refused `layout_not_tabular` | A ZIP archive, not a table. |
| 17 DASware pH CSV | no layout | The proposer asks about a series. |
| 18 Pichia online xlsx | no layout | No sheet holds a time column. |
| 19 AnMBR logbook xlsx | refused `layout_display_scaled` | Cell O26 shows its number as a percentage. |
| 20 CORA online xlsx | read | Four culture sheets; two chart tabs hold no cells. |
| 21 ambr 250 xlsx | read | All 20 culture sheets, online and offline columns. |

| Outcome | Before (20 files) | After (21 files) |
| --- | ---: | ---: |
| read | 4 | 5 |
| refused | 10 | 10 |
| no layout | 6 | 6 |

## The ambr 250 workbook

The workbook has 22 sheets. `Description` holds notes, and `Feed composition` holds the
feed concentrations of each culture. Neither has a time column.

Each of the other 20 sheets holds one culture, one vessel position. Columns A to V hold the
online series against `Time`, in hours. Columns Y to AG hold the offline samples against
`Time (h)`. Both times count from the start of the culture. One profile per sheet reads
both tables. The proposer drafts the first culture sheet and asks which table, the unit of
`Time`, and whether two constant columns are identifiers. The profiles answer the drafted
table, hours, and "value" for `Gas flow (Air/mix).SP` and `Sample volume (ml)`. The sampling-event text column and the blank and `offline data`
columns stay unread. On `T2 pH 3.5 (2)` column W holds a second `Time` in hours, which
the profile reads as a time column that no value names.

The online headers state no unit, so 8 of the 28 read columns state one. Each online header
starts with the vessel position, such as `6 - pH`. Two offline units carry a note:
`ml, adjusted for evaporation` and `g/L, residual`.

## Outcome per sheet

The output of `make intake-public-set`, unchanged. "Table reached" says how a person gets
from the proposer's draft to the profile's table. `drafted` is the draft itself. `group` is
another sheet of the drafted sheet's group. `offered` is a table the table question offers.

| File | Licence | Bytes | Download | Plain CSV parser | Proposer |
| --- | --- | ---: | --- | --- | --- |
| 01-vicell-blu/Beckman_Vi-Cell-BLU_example01_utf16.csv | MIT | 4194 | verified | refused `csv_parse_invalid` | asks identifier (16), series (1) |
| 02-vicell-xr-xlsx/Beckman_Vi-Cell-XR_example01_instrumentOutput.xlsx | MIT | 30502 | verified | refused `csv_parse_invalid` | drafts 'Run data summary', header in row 5; asks time_column (0), identifier (1) |
| 03-vicell-xr-txt/Beckman_Vi-Cell-XR_example07_instrumentOutput.txt | MIT | 5125 | verified | refused `csv_parse_invalid` | refused `layout_not_tabular` (no_header) |
| 04-nova-flex2/SampleResultsDEVICE1232021-02-18_104838.csv | MIT | 2016 | verified | refused `csv_time_column_missing` | asks elapsed_unit (2), time_column (4), identifier (13), series (1) |
| 05-cedex-bioht/roche_cedex_bioht_example03.txt | MIT | 105851 | verified | refused `csv_time_column_missing` | refused `layout_not_tabular` (no_header) |
| 06-cedex-hires/roche_cedex_hires_example_3.csv | MIT | 4194 | verified | refused `csv_time_column_missing` | asks time_column (16), identifier (12), series (7) |
| 07-nucleoview/chemometec_nucleoview_example01.csv | MIT | 1184 | verified | refused `csv_time_column_missing` | refused `layout_not_tabular` (no_header) |
| 08-dasgip-xlsx/DASGIP_DATAFILE_RS.xlsx | CC-BY-4.0 | 1762269 | verified | refused `csv_parse_invalid` | drafts 'Regime 2 data file', header in rows 1–2; no question; 232628 records |
| 09-chibio-csv/2021-08-14 03_18_40_M0_data.csv | MIT | 1368 | verified | refused `csv_time_column_missing` | asks elapsed_unit (1), identifier (32) |
| 10-xylitol-fedbatch/FedBatch_xylitol_in_YP.xlsx | CC-BY-4.0 | 193191 | verified | refused `csv_parse_invalid` | drafts 'S. cerevisiae (plasmid)', header in rows 1–2; asks table (3), series (0), unread_rows (1) |
| 11-biolector-moesm5/13104_2017_2945_MOESM5_ESM.xlsx | CC-BY-4.0 | 33053 | verified | refused `csv_parse_invalid` | refused `layout_not_tabular` (no_header) |
| 12-biolector-xt-zip/bifid_defcom_fair_dataset_v1.0.0.zip | CC-BY-4.0 | 3225392 | verified | refused `csv_parse_invalid` | refused `layout_not_tabular` (nul) |
| 13-growth-profiler/GP_20231129_112233_OD.xlsx | CC-BY-4.0 | 131658 | verified | refused `csv_parse_invalid` | drafts 'Sheet 1 - GP_20231129_112233_OD', header in row 36; no question; refused `layout_header_repeated` |
| 14-pioreactor/od_readings_with_too_frequently_outlier_detections.csv | MIT | 571418 | verified | 32832 records | asks identifier (2) |
| 15-infors-labfors/cultivation_MIMO.xlsx | CC-BY-4.0 | 4520045 | verified | refused `csv_parse_invalid` | drafts 'Online1', header in row 1; asks table (3), identifier (1) |
| 16-dryad-fermenter-zip/Fermenter.zip | CC0-1.0 | 5884756 | verified | refused `csv_parse_invalid` | refused `layout_not_tabular` (nul) |
| 17-gasonly-ph/Arossa___Alsolami_et_al_pH_data.csv | CC0-1.0 | 41932 | verified | refused `csv_time_column_missing` | asks series (1) |
| 18-pichia-online/Dataset_online.xlsx | CC-BY-4.0 | 4801139 | verified | refused `csv_parse_invalid` | drafts '1', header in rows 1–2; asks time_column (0) |
| 19-anmbr-logbook/AnMBR_Logbook.xlsx | CC-BY-4.0 | 107446 | verified | refused `csv_parse_invalid` | drafts 'Sheet1', header in rows 1–2; asks identifier (4), shape (2) |
| 20-cora-online/Additional file 3_v2.0.xlsx | CC0-1.0 | 8466431 | verified | refused `csv_parse_invalid` | drafts 'PpCB21-PEJY_R2 (FB240722)', header in row 1; asks table (4), time_column (3), identifier (19) |
| 21-ambr250-mucic/Tamminen2022_ambr_online_offline_data.xlsx | CC-BY-4.0 | 16977935 | verified | refused `csv_parse_invalid` | drafts 'D-161646 pH 4 (1)', header in row 1; asks table (11), elapsed_unit (1), identifier (2) |

| Workbook | Sheet | Series | Workbook reader | Table reached |
| --- | --- | --- | --- | --- |
| Beckman_Vi-Cell-XR_example01_instrumentOutput.xlsx | Run data summary |  | refused `timestamp_format_invalid`: does not match the strict ISO-8601 timestamp policy at 'Run data summary'!E7 | drafted |
| DASGIP_DATAFILE_RS.xlsx | Regime 2 data file | FLSCN11 | read: 58157 records; 12 of 13 columns state a unit | drafted |
| DASGIP_DATAFILE_RS.xlsx | Regime 2 data file | FLSCN8_AOX1 | read: 58157 records; 12 of 13 columns state a unit | drafted |
| DASGIP_DATAFILE_RS.xlsx | Regime 2 data file | MUTs | read: 58157 records; 12 of 13 columns state a unit | drafted |
| DASGIP_DATAFILE_RS.xlsx | Regime 2 data file | XUMP– | read: 58157 records; 12 of 13 columns state a unit | drafted |
| DASGIP_DATAFILE_RS.xlsx | Readme |  | no profile: Strain names and set points; no time column. |  |
| FedBatch_xylitol_in_YP.xlsx | Description |  | no profile: A description and a strain list; no time column. |  |
| FedBatch_xylitol_in_YP.xlsx | S. cerevisiae (plasmid) |  | refused `time_missing`: is missing for the reading in column 'HPLC data (g/L) / Pyruvate' at 'S. cerevisiae (plasmid)'!C15 | drafted |
| FedBatch_xylitol_in_YP.xlsx | S. cerevisiae (0 and 1 copy) |  | refused `time_missing`: is missing for the reading in column 'HPLC data (g/L) / Pyruvate' at 'S. cerevisiae (0 and 1 copy)'!C15 | group |
| FedBatch_xylitol_in_YP.xlsx | S. cerevisiae (2 copy) |  | refused `time_missing`: is missing for the reading in column 'HPLC data (g/L) / Pyruvate' at 'S. cerevisiae (2 copy)'!C15 | group |
| FedBatch_xylitol_in_YP.xlsx | S. cerevisiae (3 copy) |  | refused `time_missing`: is missing for the reading in column 'HPLC data (g/L) / Pyruvate' at 'S. cerevisiae (3 copy)'!C15 | group |
| FedBatch_xylitol_in_YP.xlsx | S. cerevisiae (batch xylose) |  | refused `time_missing`: is missing for the reading in column 'HPLC data (g/L) / Pyruvate' at 'S. cerevisiae (batch xylose)'!C14 | group |
| FedBatch_xylitol_in_YP.xlsx | P. kudriavzevii 3 copy |  | refused `time_missing`: is missing for the reading in column 'HPLC data (g/L) / Pyruvate' at 'P. kudriavzevii 3 copy'!C12 | offered |
| FedBatch_xylitol_in_YP.xlsx | P. kudriavzevii 1 copy (Ps) |  | refused `time_missing`: is missing for the reading in column 'HPLC data (g/L) / Pyruvate' at 'P. kudriavzevii 1 copy (Ps)'!C12 | offered |
| FedBatch_xylitol_in_YP.xlsx | P. kudriavzevii 1 copy (Ct) |  | refused `time_missing`: is missing for the reading in column 'HPLC data (g/L) / Glucose' at 'P. kudriavzevii 1 copy (Ct)'!C13 | offered |
| 13104_2017_2945_MOESM5_ESM.xlsx | Sheet1 |  | refused `layout_sheet_transposed`: Sheet 'Sheet1' holds the profile's header down a column from 'Sheet1'!B1: its table is transposed | refused `layout_not_tabular` |
| GP_20231129_112233_OD.xlsx | Sheet 1 - GP_20231129_112233_OD |  | refused `layout_header_repeated`: Rows 36, 211, 386, 560, 735 and 910 of sheet 'Sheet 1 - GP_20231129_112233_OD' hold the profile's header | drafted |
| cultivation_MIMO.xlsx | Online1 |  | read: 399582 records; 16 of 18 columns state a unit | drafted |
| cultivation_MIMO.xlsx | Offline1 |  | read: 868 records; 13 of 14 columns state a unit | offered |
| cultivation_MIMO.xlsx | Meta1 |  | read: 48 records; 45 of 48 columns state a unit | offered |
| Dataset_online.xlsx | 1 |  | no profile: Input and target data; no time column. |  |
| Dataset_online.xlsx | 2 |  | no profile: Input and target data; no time column. |  |
| Dataset_online.xlsx | 3 |  | no profile: Input and target data; no time column. |  |
| Dataset_online.xlsx | 4 |  | no profile: Input and target data; no time column. |  |
| Dataset_online.xlsx | 5 |  | no profile: Input and target data; no time column. |  |
| Dataset_online.xlsx | 6 |  | no profile: Input and target data; no time column. |  |
| Dataset_online.xlsx | 7 |  | no profile: Input and target data; no time column. |  |
| Dataset_online.xlsx | 8 |  | no profile: Input and target data; no time column. |  |
| Dataset_online.xlsx | 9 |  | no profile: Input and target data; no time column. |  |
| Dataset_online.xlsx | 10 |  | no profile: Input and target data; no time column. |  |
| Dataset_online.xlsx | 11 |  | no profile: Input and target data; no time column. |  |
| Dataset_online.xlsx | 12 |  | no profile: Input and target data; no time column. |  |
| Dataset_online.xlsx | 13 |  | no profile: Input and target data; no time column. |  |
| Dataset_online.xlsx | 14 |  | no profile: Input and target data; no time column. |  |
| Dataset_online.xlsx | 15 |  | no profile: Input and target data; no time column. |  |
| Dataset_online.xlsx | 16 |  | no profile: Input and target data; no time column. |  |
| Dataset_online.xlsx | 17 |  | no profile: Input and target data; no time column. |  |
| Dataset_online.xlsx | 18 |  | no profile: Input and target data; no time column. |  |
| Dataset_online.xlsx | 19 |  | no profile: Input and target data; no time column. |  |
| Dataset_online.xlsx | 20 |  | no profile: Input and target data; no time column. |  |
| Dataset_online.xlsx | 21 |  | no profile: Input and target data; no time column. |  |
| AnMBR_Logbook.xlsx | Sheet1 |  | refused `layout_display_scaled`: is shown in the format '0%', which scales the stored number at 'Sheet1'!O26 | drafted |
| Additional file 3_v2.0.xlsx | Chart_FB240722 |  | refused `layout_sheet_not_found`: Sheet 'Chart_FB240722' is a chartsheet, not a worksheet of cells | no table: a chart tab |
| Additional file 3_v2.0.xlsx | Chart_FB240904 |  | refused `layout_sheet_not_found`: Sheet 'Chart_FB240904' is a chartsheet, not a worksheet of cells | no table: a chart tab |
| Additional file 3_v2.0.xlsx | PpCB21-PEJY_R2 (FB240722) |  | read: 189940 records; 57 of 69 columns state a unit | drafted |
| Additional file 3_v2.0.xlsx | PpCB21-PEJY_R3 (FB240722) |  | read: 187686 records; 57 of 69 columns state a unit | offered |
| Additional file 3_v2.0.xlsx | External gas calibration |  | no profile: Gas readings per calibration bottle and reactor; no time column. |  |
| Additional file 3_v2.0.xlsx | PpCB21-P_R2 (FB240904) |  | read: 159821 records; 52 of 61 columns state a unit | offered |
| Additional file 3_v2.0.xlsx | PpCB21-PEJY_R3 (FB240904) |  | read: 161179 records; 52 of 61 columns state a unit | offered |
| Tamminen2022_ambr_online_offline_data.xlsx | Description |  | no profile: Notes on the culture sheets; no time column. |  |
| Tamminen2022_ambr_online_offline_data.xlsx | Feed composition |  | no profile: Feed concentrations per culture; no time column. |  |
| Tamminen2022_ambr_online_offline_data.xlsx | D-161646 pH 4 (1) |  | read: 74965 records; 8 of 28 columns state a unit | drafted |
| Tamminen2022_ambr_online_offline_data.xlsx | D-161646 pH 4 (2) |  | read: 74952 records; 8 of 28 columns state a unit | group |
| Tamminen2022_ambr_online_offline_data.xlsx | D-161646 pH 3.5 (1) |  | read: 74984 records; 8 of 28 columns state a unit | offered |
| Tamminen2022_ambr_online_offline_data.xlsx | D-161646 pH 3.5 (2) |  | read: 74952 records; 8 of 28 columns state a unit | offered |
| Tamminen2022_ambr_online_offline_data.xlsx | T2 pH 4 (1) |  | read: 74985 records; 8 of 28 columns state a unit | offered |
| Tamminen2022_ambr_online_offline_data.xlsx | T2 pH 4 (2) |  | read: 74932 records; 8 of 28 columns state a unit | offered |
| Tamminen2022_ambr_online_offline_data.xlsx | T2 pH 3.5 (1) |  | read: 74964 records; 8 of 28 columns state a unit | offered |
| Tamminen2022_ambr_online_offline_data.xlsx | T2 pH 3.5 (2) |  | read: 74933 records; 8 of 28 columns state a unit | offered |
| Tamminen2022_ambr_online_offline_data.xlsx | T2 pH 3 (1) |  | read: 74944 records; 8 of 28 columns state a unit | offered |
| Tamminen2022_ambr_online_offline_data.xlsx | T2 pH 3 (2) |  | read: 74912 records; 8 of 28 columns state a unit | offered |
| Tamminen2022_ambr_online_offline_data.xlsx | T2 YE 1 (1) |  | read: 74964 records; 8 of 28 columns state a unit | offered |
| Tamminen2022_ambr_online_offline_data.xlsx | T2 YE 1 (2) |  | read: 74913 records; 8 of 28 columns state a unit | offered |
| Tamminen2022_ambr_online_offline_data.xlsx | T2 YE 0.5 (1) |  | read: 74964 records; 8 of 28 columns state a unit | offered |
| Tamminen2022_ambr_online_offline_data.xlsx | T2 YE 0.5 (2) |  | read: 74893 records; 8 of 28 columns state a unit | offered |
| Tamminen2022_ambr_online_offline_data.xlsx | T2 YE 0 (1) |  | read: 74964 records; 8 of 28 columns state a unit | offered |
| Tamminen2022_ambr_online_offline_data.xlsx | T2 YE 0 (2) |  | read: 74893 records; 8 of 28 columns state a unit | offered |
| Tamminen2022_ambr_online_offline_data.xlsx | T2 glucose 10 (1) |  | read: 74944 records; 8 of 28 columns state a unit | offered |
| Tamminen2022_ambr_online_offline_data.xlsx | T2 glucose 10 (2) |  | read: 74873 records; 8 of 28 columns state a unit | offered |
| Tamminen2022_ambr_online_offline_data.xlsx | T2 glucose 50 (1) |  | read: 74944 records; 8 of 28 columns state a unit | offered |
| Tamminen2022_ambr_online_offline_data.xlsx | T2 glucose 50 (2) |  | read: 74873 records; 8 of 28 columns state a unit | offered |
