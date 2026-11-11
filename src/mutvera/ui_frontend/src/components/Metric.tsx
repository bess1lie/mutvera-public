import { forwardRef, type ReactNode } from 'react';

type Tone = 'default' | 'good' | 'bad' | 'warn' | 'accent';

type MetricProps = {
  label: string;
  icon?: ReactNode;
  value: ReactNode;
  unit?: string;
  sub?: ReactNode;
  tone?: Tone;
  onClick?: () => void;
  tooltip?: string;
};

export const Metric = forwardRef<HTMLButtonElement, MetricProps>(function Metric(
  { label, icon, value, unit, sub, tone = 'default', onClick, tooltip },
  ref,
) {
  const inner = (
    <>
      <span className="metric-label">
        {icon}
        {label}
      </span>
      <span className="metric-value">
        {value}
        {unit ? <span className="unit">{unit}</span> : null}
      </span>
      {sub ? <span className="metric-sub">{sub}</span> : null}
    </>
  );
  const cls = `metric tone-${tone}`;
  if (onClick) {
    return (
      <button ref={ref} type="button" className={cls} onClick={onClick} data-tooltip={tooltip}>
        {inner}
      </button>
    );
  }
  return (
    <div className={cls} data-tooltip={tooltip}>
      {inner}
    </div>
  );
});
