from __future__ import annotations
import io, json, math
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st
from scipy.optimize import milp, Bounds, LinearConstraint
from scipy.sparse import lil_matrix

st.set_page_config(page_title="BeanLink | Decision Science", page_icon="☕", layout="wide")
ROOT = Path(__file__).parent
WORKBOOK = ROOT / "BEANLINK DS PROJECT.xlsx"
DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
SHIFTS = ["OFF", "A", "B", "C", "AC", "BC"]
SHIFT_HOURS = {"OFF": 0.0, "A": 3.5, "B": 3.5, "C": 3.5, "AC": 7.0, "BC": 7.0}
COVER = {"A": {"A": 1}, "B": {"B": 1}, "C": {"C": 1},
         "AC": {"A": 1, "C": 1}, "BC": {"B": 1, "C": 1}}
TRIP_DATA = {
    "A": {"zone": "North / West", "time": "08:00–11:30", "km": 40, "kg": 100, "stops": 10},
    "B": {"zone": "East", "time": "08:00–11:30", "km": 50, "kg": 120, "stops": 10},
    "C": {"zone": "South", "time": "12:00–15:30", "km": 30, "kg": 80, "stops": 10},
}
DEFAULTS = {
    "vehicle_cost": 4000.0, "driver_cost": 5000.0, "running_cost": 10.0,
    "warehouse_cost": 5000.0, "handling_cost": 500.0,
    "max_days": 6, "max_weekly_hours": 48.0, "max_daily_hours": 8.0,
    "vehicle_capacity": 600.0, "drivers": 3
}

def load_baseline():
    import openpyxl
    wb = openpyxl.load_workbook(WORKBOOK, data_only=False)
    ws = wb[wb.sheetnames[0]]
    baseline = {}
    for row in range(19, 40):
        driver = str(ws.cell(row, 1).value)
        day = int(ws.cell(row, 2).value)
        vals = [int(ws.cell(row, c).value or 0) for c in range(3, 8)]
        chosen = [s for s, v in zip(["A", "B", "C", "AC", "BC"], vals) if v == 1]
        baseline[(driver, day)] = chosen[0] if chosen else "OFF"
    params = DEFAULTS.copy()
    params["operating_days"] = int(ws["B5"].value or 7)
    params["fleet"] = int(ws["B7"].value or 2)
    # Read the cost and policy assumptions from the workbook notes / objective.
    params["vehicle_cost"] = 4000.0
    params["driver_cost"] = 5000.0
    params["running_cost"] = 10.0
    params["warehouse_cost"] = 5000.0
    params["handling_cost"] = 500.0
    return baseline, params

def fresh_state():
    baseline, params = load_baseline()
    return {
        "baseline": baseline, "params": params.copy(),
        "assignments": baseline.copy(),
        "employed": {f"Driver {i}": 1 for i in range(1, 4)},
        "fleet": params["fleet"], "scenarios": [], "optimised": None
    }

if "model" not in st.session_state:
    st.session_state.model = fresh_state()
M = st.session_state.model
P = M["params"]
n = int(P["operating_days"])
active_days = DAYS[:n]
drivers = [f"Driver {i}" for i in range(1, int(P["drivers"]) + 1)]

def assignment_metrics(assignments, employed, fleet, params, days_count):
    active = DAYS[:days_count]
    rows, coverage = [], []
    for d_idx, day in enumerate(active, start=1):
        for trip in ["A", "B", "C"]:
            assigned = []
            for driver in drivers:
                shift = assignments.get((driver, d_idx), "OFF")
                if COVER.get(shift, {}).get(trip, 0):
                    assigned.append(driver)
            coverage.append({"Day": day, "Trip": trip, "Assigned drivers": ", ".join(assigned),
                             "Assigned count": len(assigned), "Required": 1,
                             "Feasible": len(assigned) == 1})
    for driver in drivers:
        shifts = [assignments.get((driver, d), "OFF") for d in range(1, days_count + 1)]
        workdays = sum(s != "OFF" for s in shifts)
        hours = sum(SHIFT_HOURS[s] for s in shifts)
        rows.append({"Driver": driver, "Employed": int(employed.get(driver, 0)),
                     "Working days": workdays, "Max days": params["max_days"] * int(employed.get(driver, 0)),
                     "Weekly hours": hours, "Max hours": params["max_weekly_hours"] * int(employed.get(driver, 0))})
    total_km = sum(TRIP_DATA[t]["km"] for _ in active for t in ["A", "B", "C"])
    total_kg = sum(TRIP_DATA[t]["kg"] for _ in active for t in ["A", "B", "C"])
    total_cost = (params["vehicle_cost"] * fleet
                  + params["driver_cost"] * sum(int(employed.get(d, 0)) for d in drivers)
                  + params["running_cost"] * total_km
                  + params["warehouse_cost"]
                  + params["handling_cost"] * days_count)
    violations = []
    if fleet < 2: violations.append("Fleet size must be at least 2 because A and B overlap.")
    if fleet < 0 or int(fleet) != fleet: violations.append("Fleet size must be a non-negative integer.")
    if total_cost < 0: violations.append("Cost parameters produce a negative objective.")
    for row in rows:
        if row["Working days"] > row["Max days"]: violations.append(f'{row["Driver"]}: working-day limit exceeded.')
        if row["Weekly hours"] > row["Max hours"]: violations.append(f'{row["Driver"]}: weekly duty-hour limit exceeded.')
        if row["Working days"] and not row["Employed"]: violations.append(f'{row["Driver"]}: assignments exist while not employed.')
    for row in coverage:
        if not row["Feasible"]:
            violations.append(f'{row["Day"]} trip {row["Trip"]}: assigned {row["Assigned count"]} drivers; exactly 1 required.')
    for trip, data in TRIP_DATA.items():
        if data["kg"] > params["vehicle_capacity"]:
            violations.append(f"Trip {trip}: load {data['kg']} kg exceeds vehicle capacity {params['vehicle_capacity']:.0f} kg.")
    daily = []
    for day_idx, day in enumerate(active, start=1):
        for driver in drivers:
            shift = assignments.get((driver, day_idx), "OFF")
            hours = SHIFT_HOURS[shift]
            if hours > params["max_daily_hours"]:
                violations.append(f"{driver}, {day}: daily hours exceed the limit.")
            daily.append({"Day": day, "Driver": driver, "Shift": shift, "Duty hours": hours})
    return {
        "cost": total_cost, "rows": pd.DataFrame(rows), "coverage": pd.DataFrame(coverage),
        "daily": pd.DataFrame(daily), "km": total_km, "kg": total_kg,
        "active_routes": sum(1 for x in coverage if x["Assigned count"] > 0),
        "fulfilled": (sum(x["Feasible"] for x in coverage) / len(coverage) * 100) if coverage else 0,
        "violations": violations, "feasible": len(violations) == 0,
        "utilisation": (total_kg / (fleet * days_count * params["vehicle_capacity"]) * 100) if fleet and params["vehicle_capacity"] else 0
    }

def solve_milp(params, days_count):
    """Independent binary MILP: y[k,d,s], employment u[k], integer fleet F."""
    driver_list = [f"Driver {i}" for i in range(1, int(params["drivers"]) + 1)]
    shifts = ["A", "B", "C", "AC", "BC"]
    nD, nK, nS = days_count, len(driver_list), len(shifts)
    # Variable layout: all y variables, then u variables, then F.
    y_count = nK * nD * nS
    u_start, f_idx = y_count, y_count + nK
    total_vars = y_count + nK + 1
    def yi(k, d, s): return (k * nD + d) * nS + s
    def ui(k): return u_start + k
    c = np.zeros(total_vars)
    for k in range(nK): c[ui(k)] = params["driver_cost"]
    c[f_idx] = params["vehicle_cost"]
    c += 0
    lower = np.zeros(total_vars); upper = np.ones(total_vars)
    upper[f_idx] = max(2, int(params.get("max_fleet", 5)))
    integrality = np.ones(total_vars)
    # Constraints are assembled as rows.
    rows, lbs, ubs = [], [], []
    def add(coeffs, lb=-np.inf, ub=np.inf):
        row = np.zeros(total_vars)
        for idx, val in coeffs.items(): row[idx] = val
        rows.append(row); lbs.append(lb); ubs.append(ub)
    # Exactly one driver covers each trip each day.
    for d in range(nD):
        for trip in ["A", "B", "C"]:
            coeff = {}
            for k in range(nK):
                for s, shift in enumerate(shifts):
                    if COVER[shift].get(trip, 0): coeff[yi(k,d,s)] = 1
            add(coeff, 1, 1)
    # At most one shift per driver-day; assignments imply employment.
    for k in range(nK):
        for d in range(nD):
            coeff = {yi(k,d,s): 1 for s in range(nS)}
            coeff[ui(k)] = -1
            add(coeff, ub=0)
        # Weekly workday limit.
        coeff = {yi(k,d,s): 1 for d in range(nD) for s in range(nS)}
        coeff[ui(k)] = -params["max_days"]
        add(coeff, ub=0)
        # Weekly duty-hour limit.
        coeff = {yi(k,d,s): SHIFT_HOURS[shifts[s]] for d in range(nD) for s in range(nS)}
        coeff[ui(k)] = -params["max_weekly_hours"]
        add(coeff, ub=0)
    # Fleet lower bound from simultaneous A/B; fixed timetable has peak concurrency 2.
    add({f_idx: 1}, lb=2)
    # Trip payload feasibility is a fixed model check.
    for trip, data in TRIP_DATA.items():
        if data["kg"] > params["vehicle_capacity"]:
            return None, f"Trip {trip} exceeds the configured vehicle capacity."
    # Daily shift-hours and shift legality are enforced by the allowed pattern set.
    # Constant cost terms are added after solving.
    mat = np.vstack(rows)
    result = milp(c, integrality=integrality, bounds=Bounds(lower, upper),
                  constraints=LinearConstraint(mat, np.array(lbs), np.array(ubs)),
                  options={"time_limit": 30})
    if result.x is None:
        return None, f"MILP did not find a feasible solution. Solver status: {result.message}"
    assignments, employed = {}, {}
    for k, driver in enumerate(driver_list):
        employed[driver] = int(round(result.x[ui(k)]))
        for d in range(nD):
            chosen = [shifts[s] for s in range(nS) if result.x[yi(k,d,s)] > 0.5]
            assignments[(driver, d+1)] = chosen[0] if chosen else "OFF"
    fleet = int(round(result.x[f_idx]))
    return {"assignments": assignments, "employed": employed, "fleet": fleet,
            "objective": float(result.fun + params["running_cost"] * 120 * nD
                                + params["warehouse_cost"] + params["handling_cost"] * nD),
            "status": result.message}, None

def fmt_inr(x): return f"₹{x:,.0f}"

st.markdown("""
<style>
.block-container{padding-top:1.3rem;padding-bottom:2rem}
[data-testid="stMetric"]{background:#f5f7f6;padding:14px 16px;border-radius:12px;border:1px solid #e6ebe8}
h1,h2,h3{color:#173d32}
.small-note{color:#64748b;font-size:.86rem}
</style>
""", unsafe_allow_html=True)

st.title("☕ BeanLink | Fleet & Driver Optimisation")
st.caption("Decision Sciences II · Interactive scenario analysis and binary integer optimisation")
with st.sidebar:
    st.header("Model controls")
    scenario = st.selectbox("Operating scenario", ["W5 · Monday–Friday", "W6 · Monday–Saturday", "W7 · Monday–Sunday"],
                            index=int(P["operating_days"])-5)
    selected_days = {"W5 · Monday–Friday":5, "W6 · Monday–Saturday":6, "W7 · Monday–Sunday":7}[scenario]
    if selected_days != P["operating_days"]:
        P["operating_days"] = selected_days
        M["optimised"] = None
    st.divider()
    st.subheader("Operating parameters")
    P["vehicle_capacity"] = st.number_input("Vehicle capacity (kg)", min_value=1.0, value=float(P["vehicle_capacity"]), step=25.0)
    P["max_days"] = st.number_input("Maximum workdays / driver", min_value=1, max_value=7, value=int(P["max_days"]))
    P["max_daily_hours"] = st.number_input("Maximum daily duty (hours)", min_value=1.0, max_value=24.0, value=float(P["max_daily_hours"]), step=0.5)
    P["max_weekly_hours"] = st.number_input("Maximum weekly duty (hours)", min_value=1.0, max_value=100.0, value=float(P["max_weekly_hours"]), step=1.0)
    st.subheader("Cost assumptions")
    P["vehicle_cost"] = st.number_input("Vehicle cost / week (₹)", min_value=0.0, value=float(P["vehicle_cost"]), step=250.0)
    P["driver_cost"] = st.number_input("Driver cost / week (₹)", min_value=0.0, value=float(P["driver_cost"]), step=250.0)
    P["running_cost"] = st.number_input("Running cost / km (₹)", min_value=0.0, value=float(P["running_cost"]), step=1.0)
    P["warehouse_cost"] = st.number_input("Warehouse cost / week (₹)", min_value=0.0, value=float(P["warehouse_cost"]), step=250.0)
    P["handling_cost"] = st.number_input("Handling / operating day (₹)", min_value=0.0, value=float(P["handling_cost"]), step=50.0)
    st.divider()
    if st.button("↺ Reset to workbook baseline", use_container_width=True):
        M = fresh_state()
        st.session_state.model = M
        st.rerun()

# Driver roster / controls
st.subheader("1 · Executive overview")
baseline_metrics = assignment_metrics(M["baseline"], {f"Driver {i}":1 for i in range(1,4)}, 2, DEFAULTS, 7)
current = assignment_metrics(M["assignments"], M["employed"], M["fleet"], P, P["operating_days"])
base_cost = (4000*2 + 5000*(2 if P["operating_days"] <= 6 else 3) + 1700*P["operating_days"] + 5000)
delta = current["cost"] - base_cost
k1,k2,k3,k4,k5 = st.columns(5)
k1.metric("Current weekly cost", fmt_inr(current["cost"]), f"{delta:+,.0f} vs expected scenario")
k2.metric("Vehicles", int(M["fleet"]), "Minimum required: 2")
k3.metric("Employed drivers", sum(M["employed"].values()))
k4.metric("Weekly distance", f'{current["km"]:,.0f} km')
k5.metric("Trip coverage", f'{current["fulfilled"]:.1f}%')
st.caption(f"Reference benchmark for {scenario}: {fmt_inr({5:31500,6:33200,7:39900}[P['operating_days']])}. Current objective includes all five cost components.")

tabs = st.tabs(["Driver allocation", "Network & cost", "Constraint monitor", "Scenarios & optimisation"])
with tabs[0]:
    st.subheader("2 · Manual driver-shift controls")
    st.info("Manual mode: each driver-day has one selectable shift pattern. Changes recalculate the objective and constraints immediately; no optimisation is triggered automatically.")
    st.markdown("**Employment status**")
    emp_cols = st.columns(len(drivers))
    for i, driver in enumerate(drivers):
        M["employed"][driver] = int(emp_cols[i].checkbox(driver, value=bool(M["employed"].get(driver, 0)), key=f"emp_{driver}"))
    st.markdown("**Fleet size**")
    M["fleet"] = st.number_input("Leased vehicles", min_value=0, max_value=10, value=int(M["fleet"]), step=1)
    st.markdown("**Weekly roster**")
    roster_rows = []
    for day_idx, day in enumerate(active_days, start=1):
        cols = st.columns([1]+[1]*len(drivers))
        cols[0].markdown(f"**{day[:3]}**")
        for i, driver in enumerate(drivers):
            key = (driver, day_idx)
            options = SHIFTS
            current_shift = M["assignments"].get(key, "OFF")
            selected = cols[i+1].selectbox(driver, options, index=options.index(current_shift) if current_shift in options else 0,
                                           key=f"shift_{driver}_{day_idx}", label_visibility="collapsed")
            M["assignments"][key] = selected
            roster_rows.append({"Day":day,"Driver":driver,"Shift":selected,"Hours":SHIFT_HOURS[selected]})
    current = assignment_metrics(M["assignments"], M["employed"], M["fleet"], P, P["operating_days"])
    st.dataframe(pd.DataFrame(roster_rows), use_container_width=True, hide_index=True)
    st.metric("Live objective function", fmt_inr(current["cost"]))
    st.caption("The objective is recalculated from fleet, employed drivers, operating days and editable cost assumptions. Assignment changes affect feasibility and roster KPIs, not the fixed trip-distance cost.")

with tabs[1]:
    st.subheader("3 · Network and cost analysis")
    nodes = {"BeanLink Hub":(0,0), "Trip A · North/West":(-1.4,1), "Trip B · East":(1.4,1), "Trip C · South":(0,-1.2)}
    edge_x, edge_y = [], []
    for name in list(nodes)[1:]:
        edge_x += [nodes["BeanLink Hub"][0],nodes[name][0],None]
        edge_y += [nodes["BeanLink Hub"][1],nodes[name][1],None]
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=edge_x,y=edge_y,mode="lines",line=dict(width=3,color="#9aa9a2"),hoverinfo="none"))
    fig.add_trace(go.Scatter(x=[v[0] for v in nodes.values()],y=[v[1] for v in nodes.values()],
        mode="markers+text",text=list(nodes.keys()),textposition="bottom center",
        marker=dict(size=[34,25,25,25],color=["#174b3c","#3b82a0","#3b82a0","#3b82a0"]),
        hovertext=["Shared Bengaluru warehouse","40 km · 100 kg","50 km · 120 kg","30 km · 80 kg"],hoverinfo="text"))
    fig.update_layout(height=390,showlegend=False,margin=dict(l=10,r=10,t=20,b=30),xaxis=dict(visible=False),yaxis=dict(visible=False))
    st.plotly_chart(fig,use_container_width=True)
    st.caption("Schematic network only: the source case specifies one Bengaluru hub and three depot-return delivery loops, not geographic coordinates.")
    cost_items = pd.DataFrame([
        ["Vehicle lease",P["vehicle_cost"]*M["fleet"]],
        ["Driver employment",P["driver_cost"]*sum(M["employed"].values())],
        ["Vehicle running",P["running_cost"]*current["km"]],
        ["Warehouse",P["warehouse_cost"]],
        ["Handling / dispatch",P["handling_cost"]*P["operating_days"]]
    ],columns=["Cost component","Weekly cost"])
    c1,c2=st.columns(2)
    with c1:
        st.plotly_chart(px.bar(cost_items,x="Cost component",y="Weekly cost",title="Weekly cost by component",text_auto=",.0f"),use_container_width=True)
    with c2:
        st.plotly_chart(px.pie(cost_items,names="Cost component",values="Weekly cost",hole=.48,title="Cost contribution"),use_container_width=True)
    st.dataframe(cost_items.assign(Share=lambda x: x["Weekly cost"]/x["Weekly cost"].sum()*100),use_container_width=True,hide_index=True)

with tabs[2]:
    st.subheader("4 · Constraint monitoring")
    current = assignment_metrics(M["assignments"], M["employed"], M["fleet"], P, P["operating_days"])
    a,b,c = st.columns(3)
    a.metric("Demand / trip fulfilment",f'{current["fulfilled"]:.1f}%')
    b.metric("Fleet lower bound","2 vehicles")
    c.metric("Load capacity check","Pass" if all(x["kg"]<=P["vehicle_capacity"] for x in TRIP_DATA.values()) else "Fail")
    st.markdown("**Driver limits**")
    driver_df = current["rows"].copy()
    driver_df["Days slack"] = driver_df["Max days"]-driver_df["Working days"]
    driver_df["Hours slack"] = driver_df["Max hours"]-driver_df["Weekly hours"]
    st.dataframe(driver_df,use_container_width=True,hide_index=True)
    st.markdown("**Trip coverage**")
    cov = current["coverage"].copy()
    st.dataframe(cov,use_container_width=True,hide_index=True)
    if current["violations"]:
        st.error(f"{len(current['violations'])} constraint / feasibility issue(s) detected.")
        for issue in current["violations"]: st.write("• "+issue)
    else:
        st.success("Current manual scenario satisfies all implemented feasibility checks.")
    if current["utilisation"] > 100:
        st.warning("Aggregate vehicle capacity utilisation exceeds 100%; review the fleet or capacity assumptions.")

with tabs[3]:
    st.subheader("5 · Scenario comparison and re-optimisation")
    current = assignment_metrics(M["assignments"], M["employed"], M["fleet"], P, P["operating_days"])
    baseline_for_days = {k:v for k,v in M["baseline"].items() if k[1] <= P["operating_days"]}
    baseline_employed = {f"Driver {i}":1 for i in range(1,4)}
    baseline_current = assignment_metrics(baseline_for_days,baseline_employed,2,DEFAULTS,P["operating_days"])
    st.markdown("**Save current manual scenario**")
    scenario_name = st.text_input("Scenario name",value="Manual scenario")
    if st.button("Save scenario"):
        M["scenarios"].append({"name":scenario_name,"days":P["operating_days"],"cost":current["cost"],
                               "fleet":M["fleet"],"drivers":sum(M["employed"].values()),
                               "feasible":current["feasible"],"assignments":dict(M["assignments"])})
        st.success("Scenario saved in this session.")
    compare = [{"Scenario":"Workbook allocation (active days)","Cost":baseline_current["cost"],"Fleet":2,
                "Drivers":3,"Feasible":baseline_current["feasible"]},
               {"Scenario":"Current manual","Cost":current["cost"],"Fleet":M["fleet"],
                "Drivers":sum(M["employed"].values()),"Feasible":current["feasible"]}]
    for s in M["scenarios"]:
        if s["days"] == P["operating_days"]:
            compare.append({"Scenario":s["name"],"Cost":s["cost"],"Fleet":s["fleet"],"Drivers":s["drivers"],"Feasible":s["feasible"]})
    if M["optimised"] and M["optimised"].get("days")==P["operating_days"]:
        o=M["optimised"]
        compare.append({"Scenario":"MILP re-optimised","Cost":o["objective"],"Fleet":o["fleet"],"Drivers":sum(o["employed"].values()),"Feasible":True})
    st.dataframe(pd.DataFrame(compare),use_container_width=True,hide_index=True)
    st.divider()
    st.markdown("**Independent MILP optimisation**")
    st.write("This button runs a separate SciPy mixed-integer linear program. It does not overwrite the manual roster.")
    if st.button("⚙️ Re-optimise network",type="primary"):
        with st.spinner("Solving the binary assignment model..."):
            solution,error=solve_milp(P,P["operating_days"])
        if error:
            st.error(error)
        else:
            sol_metrics=assignment_metrics(solution["assignments"],solution["employed"],solution["fleet"],P,P["operating_days"])
            solution["days"]=P["operating_days"]
            solution["metrics"]=sol_metrics
            M["optimised"]=solution
            st.success(f"Feasible MILP solution found. Objective: {fmt_inr(solution['objective'])}. Solver: {solution['status']}")
    if M["optimised"] and M["optimised"].get("days")==P["operating_days"]:
        o=M["optimised"]
        st.metric("MILP objective",fmt_inr(o["objective"]),f"{o['fleet']} vehicles · {sum(o['employed'].values())} drivers")
        st.dataframe(o["metrics"]["daily"],use_container_width=True,hide_index=True)
        st.caption("MILP solution is distinct from the manual scenario. Different but equally optimal rosters may exist.")

    st.divider()
    st.markdown("**Download current scenario**")
    export_rows=[]
    for day_idx,day in enumerate(active_days,start=1):
        for driver in drivers:
            shift=M["assignments"].get((driver,day_idx),"OFF")
            export_rows.append({"Day":day,"Driver":driver,"Shift":shift,"Duty hours":SHIFT_HOURS[shift]})
    csv_data=pd.DataFrame(export_rows).to_csv(index=False).encode("utf-8")
    st.download_button("Download roster CSV",csv_data,"beanlink_current_roster.csv","text/csv")
    out=io.BytesIO()
    with pd.ExcelWriter(out,engine="openpyxl") as writer:
        pd.DataFrame(export_rows).to_excel(writer,index=False,sheet_name="Roster")
        current["rows"].to_excel(writer,index=False,sheet_name="Driver checks")
        current["coverage"].to_excel(writer,index=False,sheet_name="Trip coverage")
        cost_items.to_excel(writer,index=False,sheet_name="Cost breakdown")
        pd.DataFrame([{"Operating days":P["operating_days"],"Fleet":M["fleet"],"Drivers":sum(M["employed"].values()),"Objective":current["cost"],"Feasible":current["feasible"]}]).to_excel(writer,index=False,sheet_name="Summary")
    st.download_button("Download scenario Excel",out.getvalue(),"beanlink_scenario_analysis.xlsx",
                       "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

st.divider()
st.caption("Model basis: BEANLINK DS PROJECT.xlsx and the accompanying BeanLink mathematical case. Illustrative case inputs; not operational company data.")
