// The controls of the kit's patterns as the front end writes them (docs/kit-integration.md §5.3):
// buttons, form fields and check boxes (pattern 2), the inline alert and the badge. The kit has
// no React components; the markup is its own (contract/patterns/README.md and examples/), and
// every class name comes from `classes` of @papaia/kit.

import { classes } from "@papaia/kit";
import { useId, type ButtonHTMLAttributes, type HTMLAttributes, type InputHTMLAttributes, type ReactNode } from "react";

import { useI18n } from "../i18n";
import { Icon, type SymbolName } from "./Icon";

/** The kit's four looks of a button: one primary action per view, destructive ones in `danger`. */
export type Variant = "primary" | "secondary" | "danger" | "ghost";

/** One class attribute from the kit's class and the caller's own (layout hooks such as `mail-back`). */
function joined(kit: string, own: string | undefined): string {
  return own ? `${kit} ${own}` : kit;
}

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: Variant;
  /** The kit's small button: 2rem high. */
  size?: "sm";
  /** A symbol of the sprite before the label. */
  icon?: SymbolName;
  /** Waiting for its own request: not pressable again, and said so to assistive technology. */
  busy?: boolean;
}

/**
 * `button.pk-btn` with its variant. It is a plain button unless `type` says otherwise, so a
 * button inside a form never submits it by accident.
 */
export function Button({
  variant = "secondary",
  size,
  icon,
  busy = false,
  type = "button",
  className,
  disabled,
  children,
  ...rest
}: ButtonProps) {
  return (
    <button
      {...rest}
      type={type}
      className={joined(classes.btn, className)}
      data-pk-variant={variant}
      data-pk-size={size}
      disabled={disabled || busy}
      aria-busy={busy || undefined}
    >
      {icon ? <Icon name={icon} /> : null}
      {children}
    </button>
  );
}

export interface IconButtonProps extends Omit<ButtonProps, "icon" | "children"> {
  /** The button's name: a symbol-only button is named by its `aria-label`. */
  label: string;
  icon: SymbolName;
}

/** A symbol-only button (`data-pk-icon-only`), ghost and small unless said otherwise. */
export function IconButton({ label, icon, variant = "ghost", size = "sm", ...rest }: IconButtonProps) {
  return (
    <Button {...rest} variant={variant} size={size} data-pk-icon-only="" aria-label={label}>
      <Icon name={icon} />
    </Button>
  );
}

/** What a form field hands its control: the id its label names and the ARIA of pattern 2. */
export interface ControlProps {
  id: string;
  required?: boolean;
  "aria-required"?: true;
  "aria-describedby"?: string;
  "aria-invalid"?: true;
}

interface FieldProps {
  label: ReactNode;
  /** A line below the control that explains it, linked by `aria-describedby`. */
  hint?: ReactNode;
  /** What is wrong with the value, linked first; the control is marked invalid. */
  error?: ReactNode;
  /** Required: "(Pflicht)" in the label, `required` and `aria-required` on the control. */
  required?: boolean;
  /** The control's id; a generated one otherwise. */
  id?: string;
  className?: string;
  /** The control, written with the props it receives. */
  children: (control: ControlProps) => ReactNode;
}

/**
 * A field of pattern 2 (`div.pk-field`): the label above the control and tied to it, then the
 * hint and the error, each a paragraph with an id the control's `aria-describedby` names.
 */
export function Field({ label, hint, error, required = false, id, className, children }: FieldProps) {
  const { t } = useI18n();
  const generated = useId();
  const controlId = id ?? generated;
  const hintId = `${controlId}-hint`;
  const errorId = `${controlId}-error`;
  const described = [error ? errorId : null, hint ? hintId : null].filter(Boolean).join(" ");
  return (
    <div className={joined(classes.field, className)}>
      <label htmlFor={controlId}>
        {label}
        {required ? ` ${t("form.required")}` : null}
      </label>
      {children({
        id: controlId,
        required: required || undefined,
        "aria-required": required ? true : undefined,
        "aria-describedby": described || undefined,
        "aria-invalid": error ? true : undefined,
      })}
      {hint ? <p id={hintId}>{hint}</p> : null}
      {error ? (
        <p id={errorId} className={classes.fieldError}>
          {error}
        </p>
      ) : null}
    </div>
  );
}

interface CheckProps extends Omit<InputHTMLAttributes<HTMLInputElement>, "type" | "children"> {
  label: ReactNode;
  hint?: ReactNode;
}

/**
 * A check box of pattern 2: the box inside its label, which stands next to it, in a field of its
 * own; the hint below is linked by `aria-describedby`.
 */
export function Check({ label, hint, id, className, ...input }: CheckProps) {
  const generated = useId();
  const controlId = id ?? generated;
  const hintId = `${controlId}-hint`;
  return (
    <div className={joined(classes.field, className)}>
      <label htmlFor={controlId}>
        <input {...input} type="checkbox" id={controlId} aria-describedby={hint ? hintId : undefined} /> {label}
      </label>
      {hint ? <p id={hintId}>{hint}</p> : null}
    </div>
  );
}

/** The tones of the kit's messages and badges. */
export type Tone = "info" | "success" | "warning" | "error";

/** No tone is told by colour alone: each has its symbol (patterns.yaml, `symbols`). */
export const TONE_SYMBOLS: Record<Tone, SymbolName> = {
  info: "info",
  success: "circle-check",
  warning: "warning",
  error: "circle-x",
};

/**
 * The inline alert `div.pk-alert`: the tone's symbol, the message and at most a button or two
 * after it. An error is announced at once (`role="alert"`), every other tone politely.
 */
export function Notice({
  tone,
  children,
  action,
  role = tone === "error" ? "alert" : "status",
  className,
}: {
  tone: Tone;
  children: ReactNode;
  /** Buttons after the text (`pk-btn`, small). */
  action?: ReactNode;
  /** A note the page shows after an action of its own (a result line) is a status, also in red. */
  role?: "alert" | "status";
  className?: string;
}) {
  return (
    <div className={joined(classes.alert, className)} role={role} data-pk-tone={tone}>
      <Icon name={TONE_SYMBOLS[tone]} />
      <p className={classes.messageText}>{children}</p>
      {action}
    </div>
  );
}

interface BadgeProps extends HTMLAttributes<HTMLSpanElement> {
  tone?: Tone | "neutral";
  icon?: SymbolName;
}

/** A badge `span.pk-badge`: always words, a tone, a symbol where it helps. */
export function Badge({ tone = "neutral", icon, className, children, ...rest }: BadgeProps) {
  return (
    <span {...rest} className={joined(classes.badge, className)} data-pk-tone={tone}>
      {icon ? <Icon name={icon} /> : null}
      {children}
    </span>
  );
}
