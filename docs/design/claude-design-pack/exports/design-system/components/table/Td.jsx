import React from "react";
import "./Th.jsx";
export function Td({numeric=false,mono=false,strong=false,muted=false,className="",children,...rest}){
  return <td className={`fp-td${numeric?" fp-td--numeric":""}${mono?" fp-td--mono":""}${strong?" fp-td--strong":""}${muted?" fp-td--muted":""} ${className}`} {...rest}>{children}</td>;
}
