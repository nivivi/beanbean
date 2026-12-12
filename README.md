# BeanLink Decision Science Dashboard

## Run locally or in GitHub Codespaces

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\\Scripts\\activate
pip install -r requirements.txt
streamlit run app.py
```

Codespaces: open the repository in a Codespace, run the commands above in the terminal, then use **Ports → 8501 → Open in Browser**.

## What is included
- Loads the seeded driver/day/shift decisions from `BEANLINK DS PROJECT.xlsx` on first launch.
- Manual scenario analysis with one shift selector per driver-day.
- Editable operating-day scenario, fleet size, cost assumptions, duty limits and vehicle payload.
- Live objective calculation and constraint checks.
- Schematic BeanLink hub-to-trip network and cost analysis.
- Session-based scenario saving and CSV / Excel exports.
- Independent SciPy MILP re-optimisation; its result is shown separately and does not overwrite the manual roster.

## Model formulation
Binary variables `y[k,d,s]` assign driver `k` to one allowed shift `s` on day `d`; binary `u[k]` indicates employment; integer `F` is fleet size.

Minimise:

`vehicle_cost * F + driver_cost * sum(u) + running_cost * (120 * operating_days) + warehouse_cost + handling_cost * operating_days`

Subject to exact A/B/C coverage each active day; at most one shift per driver-day and assignments only for employed drivers; maximum working days and weekly duty hours per driver; fleet size at least two; fixed trip loads no greater than vehicle capacity.

Allowed shifts are A, B, C, AC and BC. A and B overlap; AC and BC represent a morning trip followed by C after the case's 30-minute break.

## Validation notes / modelling scope
- The source workbook is configured for seven operating days and contains a seeded feasible roster. The dashboard reads the workbook's decision cells as its starting allocation.
- The source workbook's Solver setup notes contain stale cell references; this app reads the actual populated data rows instead.
- The source case's fixed timetable has peak vehicle concurrency of two. If trip start/end times are changed in a future version, the fleet concurrency model must be expanded.
- The source case treats trip loads, distances and zones as fixed inputs. This app allows vehicle-capacity sensitivity testing but does not invent shipment-allocation variables or supplier/destination demand.
- The MILP uses the stated maximum daily hours via the allowed shift set (longest shift is 7 hours), maximum six working days, maximum 48 weekly hours, exact trip coverage and at least two vehicles.
- The case's documented W5/W6/W7 reference costs are ₹31,500 / ₹33,200 / ₹39,900. The app reports the live result from its selected inputs and roster; it does not hard-code these as the answer to every scenario.
- Re-optimisation uses SciPy's HiGHS MILP backend. It may return a different roster with the same optimal objective.

## Important
The dashboard is an academic decision-support implementation based on illustrative BeanLink assumptions, not a production fleet dispatch system.
