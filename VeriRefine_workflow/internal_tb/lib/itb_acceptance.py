"""Executable self-check oracle acceptance. No DUT or golden RTL is used."""
from __future__ import annotations
import json
import re
import subprocess
from pathlib import Path

VERSION = 4
class AcceptanceError(RuntimeError):
    pass

TRACE = re.compile(r'^ITB_EXPECT time=(\d+) reset=([01]) signal=(\w+) value=([01xz]+)$', re.M | re.I)
IDENT = re.compile(r'^[A-Za-z_]\w*$')

def validate_contract(plan: dict, spec: str, source: str) -> list[dict]:
    if not isinstance(plan.get('acceptance'), dict) or 'periods' not in plan['acceptance']:
        raise AcceptanceError('Plan missing acceptance.periods; regenerate verification plan')
    contracts = plan['acceptance']['periods']
    if not isinstance(contracts, list):
        raise AcceptanceError('acceptance.periods must be an array')
    outputs = {p['name'] for p in plan['interface']['outputs']}
    from verilog_parse import parse_localparam_ints
    params = parse_localparam_ints(source)
    for c in contracts:
        if c.get('signal') not in outputs:
            raise AcceptanceError('Period contract must name an observable output')
        quote = c.get('spec_citation', '')
        if not quote or quote not in spec:
            raise AcceptanceError('Period contract needs an exact specification citation')
        # Citation traceability is enforced; interpreting NL remains an assumption
        # explicitly reported, not a proof that the chosen ratio is authoritative.
        ratio = c.get('ratio')
        if type(ratio) is not int or ratio < 2:
            raise AcceptanceError('Only fixed integer division ratios >= 2 are supported')
        parameter = c.get('parameter')
        if parameter and params.get(parameter) != ratio:
            raise AcceptanceError('Period ratio disagrees with stimulus localparam')
        if not re.search(r'frequen|divid|division|period', quote, re.I):
            raise AcceptanceError('Period citation must describe frequency division or period')
    return contracts

def inspect_trace(log: str, plan: dict, contracts: list[dict] | None = None) -> dict:
    contracts = contracts or []
    if 'ITB_ACCEPT_DONE' not in log or 'ITB_ACCEPT_TIMEOUT' in log:
        raise AcceptanceError('Acceptance run did not finish')
    scenarios = {s['id'] for s in plan.get('test_scenarios', [])}
    done = set(re.findall(r'SCENARIO_DONE:([^\s]+)', log))
    if not scenarios or not scenarios <= done:
        raise AcceptanceError(f'Missing completed scenarios: {sorted(scenarios-done)}')
    matches = TRACE.findall(log)
    if len(matches) != len(re.findall(r'^ITB_EXPECT\b', log, re.M)):
        raise AcceptanceError('Malformed expected-value trace record')
    traces = {}
    for t, reset, signal, value in matches:
        if 'x' in value.lower() or 'z' in value.lower():
            raise AcceptanceError(f'Unknown expected value for {signal} at {t}')
        traces.setdefault(signal, []).append((int(t), int(reset), int(value, 2)))
    outputs = {p['name'] for p in plan['interface']['outputs']}
    for name in outputs:
        rows = traces.get(name, [])
        if len(rows) < 2 or not any(not r for _, r, _ in rows):
            raise AcceptanceError(f'No effective expected-value samples for {name}')
        if any(b[0] <= a[0] for a,b in zip(rows, rows[1:])):
            raise AcceptanceError(f'Nonmonotonic/duplicate sample times for {name}')
    measurements = []
    for c in contracts:
        rows = traces[c['signal']]
        edges, intervals, previous = [], [], None
        for t, reset, value in rows:
            if value not in (0,1):
                raise AcceptanceError('Period output must be one bit')
            if reset:
                edges, previous = [], None
                continue
            if previous is not None and t-previous[0] != 5:
                raise AcceptanceError('Period acceptance needs samples after every half-cycle (5 ns)')
            if previous is not None and previous[1] == 0 and value == 1:
                edges.append(t)
                # Discard first interval of each reset-free segment for startup.
                if len(edges) >= 3:
                    intervals.append(edges[-1]-edges[-2])
            previous = (t,value)
        expected = 10*c['ratio']
        if any(i != expected for i in intervals):
            raise AcceptanceError(f"{c['signal']}: expected period {expected} ns, observed {sorted(set(intervals))} ns")
        if len(intervals) < 3:
            raise AcceptanceError('Insufficient uninterrupted periods; provide at least 5 full output cycles')
        measurements.append({'signal':c['signal'], 'period_ns':expected, 'intervals':len(intervals)})
    return {'status':'accepted', 'semantic_scope':'declared_periods_only' if contracts else 'unverified',
            'samples':sum(map(len,traces.values())), 'periods':measurements,
            'limitation':'NL contract interpretation and full functional correctness are not proven.'}

def accept_properties(source, plan, spec, directory):
    from period_properties import attach_monitor, monitor
    contracts = validate_contract(plan, spec, source)
    attach_monitor(source, plan)
    if monitor(plan) not in source:
        raise AcceptanceError('Property monitor missing. Attach the shared monitor before acceptance.')
    outputs = {p['name'] for p in plan['interface']['outputs']}
    if outputs != {c['signal'] for c in contracts}:
        raise AcceptanceError('Property-only mode currently requires a period contract for every output')
    scenarios = {s['id'] for s in plan.get('test_scenarios', [])}
    if not scenarios:
        raise AcceptanceError('Property stimulus needs test scenarios')
    results = []
    # Legal phase/polarity changes must not be confused with incorrect periods.
    cases = [('valid', None, 0), ('valid_phase', None, 7)]
    for c in contracts:
        cases += [('double_'+c['signal'], c['signal'], 0), ('stuck_'+c['signal'], c['signal'], 0)]
    for tag, target, phase in cases:
        wires, ports = [], ['.clk(clk)']
        for c in contracts:
            n=c['signal']; period=10*c['ratio']
            if n==target and tag.startswith('double'): period*=2
            expr=f'((tick+{phase}) % {period} < {period//2})'
            if n==target and tag.startswith('stuck'):
                expr=f'(tick < {4*period} && {expr})'
            wires.append(f'wire {n} = {expr};')
            ports.append(f'.{n}({n})')
        harness=('`timescale 1ns/1ns\nmodule acceptance_tb; reg clk=0; always #5 clk=~clk;\n'
                 # Fixture time advances only out of reset, so a stimulus that opens
                 # with a long reset still sees the stuck fixture toggle before it stops
                 'integer tick=0; always #1 if (!stim.itb_accept_reset) tick=tick+1;\n'+'\n'.join(wires)+
                 '\nitb_stimulus stim('+', '.join(ports)+');\n'
                 'initial begin #1000000; $display("ITB_ACCEPT_TIMEOUT"); $finish; end\nendmodule\n')
        (directory/'stimulus.sv').write_text('`timescale 1ns/1ns\n'+source)
        hp=directory/(tag+'.harness.sv'); hp.write_text(harness)
        compile_run=subprocess.run(['iverilog','-g2012','-s','acceptance_tb','-o',str(directory/'sim.vvp'),str(directory/'stimulus.sv'),str(hp)],capture_output=True,text=True,timeout=30)
        (directory/(tag+'.compile.log')).write_text(compile_run.stdout+compile_run.stderr)
        if compile_run.returncode: raise AcceptanceError('Property checker compile failed: '+compile_run.stderr[-2000:])
        run=subprocess.run(['vvp',str(directory/'sim.vvp'),'+ITB_ACCEPTANCE'],capture_output=True,text=True,timeout=30)
        log=run.stdout+run.stderr
        (directory/(tag+'.log')).write_text(log)
        done=set(re.findall(r'SCENARIO_DONE:([^\s]+)',log))
        if run.returncode or 'ITB_ACCEPT_DONE' not in log or 'ITB_ACCEPT_TIMEOUT' in log or not scenarios <= done:
            raise AcceptanceError(f'{tag}: incomplete property-check execution/scenarios')
        expected='INTERNAL_TB_PASS' if target is None else 'INTERNAL_TB_FAIL'
        opposite='INTERNAL_TB_FAIL' if target is None else 'INTERNAL_TB_PASS'
        if log.count(expected)!=1 or opposite in log or 'ITB_INCONCLUSIVE' in log:
            raise AcceptanceError(f'{tag}: checker must produce {expected}. Preserve interfaces and scenarios. Ensure enough reset-free observation time for >=5 output periods. Do not generate a reference waveform.')
        results.append({'fixture':tag,'verdict':expected})
    return {'status':'accepted','semantic_scope':'period_properties_only', 'fixtures':results,
            'limitation':'Only declared fixed-period properties checked. Citation interpretation and full functionality are not proven.'}

def accept_itb(source: str, plan: dict, spec: str, directory: Path) -> dict:
    directory.mkdir(parents=True, exist_ok=True)
    report = {'version': VERSION, 'status':'rejected'}
    try:
        from period_properties import property_mode
        if property_mode(plan):
            report.update(accept_properties(source, plan, spec, directory))
            (directory/'report.json').write_text(json.dumps(report,indent=2)+'\n')
            return report
        from stimulus_lint import lint_acceptance_interface
        issues = lint_acceptance_interface(source, [p["name"] for p in plan["interface"]["outputs"]])
        if issues:
            raise AcceptanceError('; '.join(issues))
        outputs = plan['interface']['outputs']
        names = [p['name'] for p in outputs]
        if any(not IDENT.fullmatch(n) for n in names) or 'clk' in names:
            raise AcceptanceError('Unsupported output identifier')
        # DUT-facing inputs are held at two different constants.
        results, trajectories = [], []
        for constant in ("'0", "'1"):
            tag = 'zero' if constant == "'0" else 'one'
            ports = ', '.join(['.clk(clk)']+[f'.{n}({constant})' for n in names])
            monitor = '\n'.join(
                f'$display("ITB_EXPECT time=%0t reset=%0d signal={n} value=%b", $time, stim.itb_accept_reset, stim.itb_expected_{n});'
                for n in names)
            harness = ('`timescale 1ns/1ns\nmodule acceptance_tb; reg clk=0; always #5 clk=~clk;\n'
                       f'itb_stimulus stim({ports});\n'
                       'always @(posedge clk or negedge clk) begin #2;\n'
                       'if (stim.itb_accept_ready) begin\n' + monitor + '\nend\nend\n'
                       'initial begin #1000000; $display("ITB_ACCEPT_TIMEOUT"); $finish; end\nendmodule\n')
            (directory/'stimulus.sv').write_text('`timescale 1ns/1ns\n'+source)
            (directory/'harness.sv').write_text(harness)
            compile_result = subprocess.run(['iverilog','-g2012','-s','acceptance_tb','-o',str(directory/'sim.vvp'),str(directory/'stimulus.sv'),str(directory/'harness.sv')],capture_output=True,text=True,timeout=30)
            (directory/f'{tag}.compile.log').write_text(compile_result.stdout+compile_result.stderr)
            if compile_result.returncode:
                raise AcceptanceError('Acceptance compile failed: '+compile_result.stderr[-2000:])
            run = subprocess.run(['vvp',str(directory/'sim.vvp'),'+ITB_ACCEPTANCE'],capture_output=True,text=True,timeout=30)
            (directory/f'{tag}.log').write_text(run.stdout+run.stderr)
            if run.returncode:
                raise AcceptanceError('Acceptance simulator exited nonzero')
            results.append(inspect_trace(run.stdout,plan))
            trajectories.append(TRACE.findall(run.stdout))
        if trajectories[0] != trajectories[1]:
            raise AcceptanceError('Expected trajectory depends on DUT-facing values')
        report.update(results[0])
        report['semantic_scope'] = 'generic_oracle_independence'
        report['limitation'] = ('Structural execution and oracle independence checked; '
                                'expected-value semantic correctness is not proven.')
    except (AcceptanceError, ValueError, KeyError, TypeError, OSError, subprocess.TimeoutExpired) as exc:
        report['reason'] = str(exc)
    (directory/'report.json').write_text(json.dumps(report,indent=2)+'\n')
    if report['status'] != 'accepted':
        raise AcceptanceError(report.get('reason','Acceptance failed'))
    return report
