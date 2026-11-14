"""Fixed-period property checks, shared by acceptance and DUT simulation."""
from __future__ import annotations
import re

MARKER = '// BEGIN VERIFIED PERIOD MONITOR'

def property_mode(plan):
    contracts = plan.get('acceptance', {}).get('periods', [])
    authority = plan.get('check_authority', [])
    outputs = {p.get('name') for p in plan.get('interface', {}).get('outputs', [])}
    contract_outputs = {c.get('signal') for c in contracts}
    return bool(contracts) and bool(outputs) and outputs == contract_outputs and all(any(
        a.get('output') == c.get('signal') and a.get('check_kind') == 'property'
        for a in authority) for c in contracts)

def monitor(plan):
    parts = [MARKER, 'integer itb_property_errors=0;']
    for i,c in enumerate(plan['acceptance']['periods']):
        n=c['signal']; ratio=c['ratio']
        if not re.fullmatch(r'[A-Za-z_]\w*', n) or type(ratio) is not int or ratio < 2:
            raise ValueError('Invalid period property')
        parts.append(f'''
realtime pp_last_{i}=0, pp_start_{i}=0;
integer pp_edges_{i}=0, pp_checks_{i}=0;
reg pp_stalled_{i}=0;
always @(posedge itb_accept_reset) begin
 pp_edges_{i}=0; pp_last_{i}=0; pp_start_{i}=$realtime; pp_stalled_{i}=0;
end
always @(negedge itb_accept_reset) pp_start_{i}=$realtime;
always @(posedge {n}) begin
 if (!itb_accept_reset && itb_accept_ready && {n} === 1'b1) begin
  if (pp_edges_{i} >= 2) begin
   pp_checks_{i}=pp_checks_{i}+1;
   if (($realtime-pp_last_{i}) != {10*ratio}) begin
    itb_property_errors=itb_property_errors+1;
    $display("MISMATCH property=period signal={n} expected_ns={10*ratio} actual_ns=%0f", $realtime-pp_last_{i});
   end
  end
  pp_last_{i}=$realtime; pp_edges_{i}=pp_edges_{i}+1;
 end
end
always @(posedge clk or negedge clk) begin
 #2;
 if (!itb_accept_reset && itb_accept_ready) begin
  if ({n} !== 1'b0 && {n} !== 1'b1) begin
   itb_property_errors=itb_property_errors+1;
   $display("MISMATCH property=unknown signal={n}");
  end
  // Stalled: no edge for two periods, counted from the last edge or, when the
  // output has not toggled since reset release, from the release itself.
  if (!pp_stalled_{i} && ((pp_edges_{i}>0 && $realtime-pp_last_{i}>{20*ratio})
                          || (pp_edges_{i}==0 && $realtime-pp_start_{i}>{20*ratio}))) begin
   pp_stalled_{i}=1; itb_property_errors=itb_property_errors+1;
   $display("MISMATCH property=stalled signal={n}");
  end
 end
end
''')
    checks=' && '.join(f'pp_checks_{i} >= 3' for i in range(len(plan['acceptance']['periods'])))
    parts.append(f'''
task itb_finish;
begin
 if (itb_property_errors != 0) $display("INTERNAL_TB_FAIL scope=period_properties");
 else if ({checks}) $display("INTERNAL_TB_PASS scope=period_properties");
 else $display("ITB_INCONCLUSIVE insufficient_property_measurements");
 if ($test$plusargs("ITB_ACCEPTANCE")) $display("ITB_ACCEPT_DONE");
 $finish;
end
endtask
// END VERIFIED PERIOD MONITOR
''')
    return '\n'.join(parts)

def attach_monitor(source, plan):
    """Reject competing verdict/oracle logic rather than silently deleting it."""
    from itb_acceptance import AcceptanceError
    if MARKER in source:
        expected=monitor(plan)
        if expected not in source:
            raise AcceptanceError('Cached property monitor differs from current implementation')
        source=source.replace(expected,'')
    clean=re.sub(r'/\*.*?\*/|//[^\n]*','',source,flags=re.S)
    forbidden=r'itb_expected_|INTERNAL_TB_PASS|INTERNAL_TB_FAIL|ITB_INCONCLUSIVE|ITB_ACCEPT_DONE|MISMATCH|\$finish|\$fatal|\$stop|\bpp_|itb_property_errors|\btask\s+itb_finish'
    if re.search(forbidden,clean):
        raise AcceptanceError('Property stimulus must not implement an oracle or verdict. Keep stimulus/scenarios and call itb_finish once.')
    if len(re.findall(r'\bitb_finish\s*(?:\(\s*\))?\s*;',clean)) != 1:
        raise AcceptanceError('Property stimulus must call itb_finish exactly once after all scenarios')
    for name in ('itb_accept_reset','itb_accept_ready'):
        if name not in clean: raise AcceptanceError('Missing property interface '+name)
    return source.rsplit('endmodule',1)[0]+monitor(plan)+'\nendmodule\n'
