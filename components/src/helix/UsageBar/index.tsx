import clsx from 'clsx'

import styles from './usagebar.module.css'

import type { CSSProperties, ReactNode } from 'react'

interface UsageBarSegment {
  /* segment color */
  color: string
  /* segment value */
  value: number
}

interface UsageBarProps {
  /* segments in the bar */
  segments: UsageBarSegment[]
  backgroundColor: string
  max?: number
  /* for web accessibility */
  'aria-label': string
  /* for web accessibility */
  'aria-valuetext'?: string
  /* for styling flexibility */
  className?: string
}

export function UsageBar(props: UsageBarProps): ReactNode {
  const {
    segments,
    backgroundColor,
    max = 100,
    'aria-label': ariaLabel,
    'aria-valuetext': ariaValueText,
    className,
  } = props

  const safeMax = Math.max(0, max)
  const totalValue = segments.reduce(
    (sum, segment) => sum + Math.max(0, segment.value),
    0
  )
  const clampedTotal = Math.min(safeMax, totalValue)
  const trackStyle: CSSProperties = {
    backgroundColor,
  }

  return (
    <div
      className={clsx(styles.track, className)}
      style={trackStyle}
      role="meter"
      aria-label={ariaLabel}
      aria-valuemin={0}
      aria-valuemax={safeMax}
      aria-valuenow={clampedTotal}
      aria-valuetext={ariaValueText}
    >
      {segments.map((segment, index) => {
        const safeValue = Math.max(0, segment.value)
        const widthPercent = safeMax > 0 ? (safeValue / safeMax) * 100 : 0

        if (widthPercent === 0) {
          return null
        }

        return (
          <div
            key={`${segment.color}-${index}`}
            className={styles.segment}
            style={{
              width: `${widthPercent}%`,
              backgroundColor: segment.color,
            }}
          />
        )
      })}
    </div>
  )
}
