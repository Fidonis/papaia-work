import { Notice } from "../../frame/controls";
import { useI18n } from "../../i18n";

interface Props {
  left_out: string[];
  left_out_other: number;
  model_left_out: string | null;
}

/** What a preset names and the person does not get, said in words (nothing without it). */
export function LeftOut({ left_out, left_out_other, model_left_out }: Props) {
  const { t } = useI18n();
  const lines = [
    left_out.length ? t("presets.leftOut", { names: left_out.join(", ") }) : null,
    left_out_other
      ? // "Further" only after some were named.
        t(left_out.length ? "presets.leftOutOther" : "presets.leftOutCount", { count: String(left_out_other) })
      : null,
    model_left_out ? t("presets.modelLeftOut", { model: model_left_out }) : null,
  ].filter(Boolean);
  return lines.length ? <Notice tone="info">{lines.join(" ")}</Notice> : null;
}
