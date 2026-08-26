import React from "react";
(function(){if(typeof document==="undefined"||document.getElementById("fp-chartframe-css"))return;const s=document.createElement("style");s.id="fp-chartframe-css";s.textContent=`
.fp-cf{display:block}
.fp-cf text{font-family:var(--font-mono);font-size:var(--text-caption,12px);font-variant-numeric:tabular-nums;fill:var(--chart-axis)}
.fp-cf text.fp-cf__dl{font-family:var(--font-sans);font-weight:var(--weight-medium,500)}
.fp-cf text.fp-cf__ev{font-family:var(--font-sans);fill:var(--event)}
.fp-cf text.fp-cf__tc{fill:var(--primary-foreground)}
`;document.head.appendChild(s);})();
const SLOT=s=>`var(--chart-${((s-1)%8)+1})`;
export function ChartFrame({width=313,height=150,gutter=34,axisBand=18,xDomain=[0,312],yDomain=[0,100],xTicks=[],yTicks=[],series=[],markers=[],events=[],phases=[],cursor,directLabels=false,style,...rest}){
  const X=v=>gutter+(v-xDomain[0])/(xDomain[1]-xDomain[0])*width;
  const Y=v=>(1-(v-yDomain[0])/(yDomain[1]-yDomain[0]))*height;
  return <svg className="fp-cf" width={gutter+width} height={height+axisBand} style={style} {...rest}>
    {phases.map((p,i)=><g key={"p"+i}><rect x={X(p.from)} y={0} width={X(p.to)-X(p.from)} height={height} style={{fill:"color-mix(in srgb, var(--event) 4%, transparent)"}}></rect>{p.label?<text className="fp-cf__ev" x={X(p.from)+(events.some(e=>Math.abs(X(e.x)-X(p.from))<20)?22:5)} y={11}>{p.label}</text>:null}</g>)}
    {yTicks.map((t,i)=><g key={"y"+i}><line x1={gutter} x2={gutter+width} y1={Y(t.v)} y2={Y(t.v)} stroke="var(--chart-grid)" strokeWidth="1"></line><text x={gutter-6} y={Y(t.v)+4} textAnchor="end">{t.label??t.v}</text></g>)}
    <line x1={gutter} x2={gutter+width} y1={height} y2={height} stroke="var(--border)" strokeWidth="1"></line>
    {xTicks.map((t,i)=>cursor&&Math.abs(X(t.v)-X(cursor.x))<34?null:<text key={"x"+i} x={X(t.v)} y={height+13} textAnchor="middle">{t.label??t.v}</text>)}
    {events.map((e,i)=><g key={"e"+i}><line x1={X(e.x)} x2={X(e.x)} y1={0} y2={height} stroke="var(--event)" strokeWidth="1"></line><text className="fp-cf__ev" transform={`translate(${X(e.x)+4},4) rotate(90)`}>{e.label}</text></g>)}
    {series.map((sr,i)=>{const c=sr.color||SLOT(sr.slot??i+1);const pts=sr.points.map(p=>`${X(p[0])},${Y(p[1])}`).join(" ");const last=sr.points[sr.points.length-1];
      return <g key={"s"+i}><polyline points={pts} fill="none" stroke={c} strokeWidth="1.5"></polyline>{directLabels&&sr.label?<text className="fp-cf__dl" x={X(last[0])-2} y={Y(last[1])-5} textAnchor="end" fill={c}>{sr.label}</text>:null}</g>;})}
    {markers.map((m,i)=>{const c=m.color||SLOT(m.slot??1);return m.quality==="suspect"?
      <circle key={"m"+i} cx={X(m.x)} cy={Y(m.y)} r="3.2" fill="var(--card)" stroke={c} strokeWidth="1.5"></circle>:
      <circle key={"m"+i} cx={X(m.x)} cy={Y(m.y)} r="2.6" fill={c}></circle>;})}
    {cursor?(()=>{const cx=X(cursor.x);const lbl=cursor.label??String(cursor.x);const w=Math.max(42,lbl.length*7.2+6);
      return <g><line x1={cx} x2={cx} y1={0} y2={height} stroke="var(--primary)" strokeWidth="1"></line>
      {(cursor.dots||[]).map((d,i)=><circle key={i} cx={cx} cy={Y(d.y)} r="3" fill="var(--primary)" stroke="var(--card)" strokeWidth="1.5"></circle>)}
      <rect x={cx-w/2} y={height+1.5} width={w} height="15" rx="3" fill="var(--primary)"></rect>
      <text className="fp-cf__tc" x={cx} y={height+12.5} textAnchor="middle">{lbl}</text></g>;})():null}
  </svg>;
}
