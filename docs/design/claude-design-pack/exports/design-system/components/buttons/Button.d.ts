import * as React from "react";
export interface ButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  /** primary/secondary/ghost/destructive are --primary-teal chrome; "cta" is the reserved orange — at most ONE per screen, never a warning */
  variant?: "primary" | "secondary" | "ghost" | "destructive" | "cta";
  /** sm 28px / md 32px / lg 36px */
  size?: "sm" | "md" | "lg";
}
export declare function Button(props: ButtonProps): JSX.Element;
