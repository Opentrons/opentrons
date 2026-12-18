import { useTranslation } from 'react-i18next'

import { MenuItem, MenuList, useOnClickOutside } from '@opentrons/components'

import styles from './perstepoverflowmenu.module.css'

import type { ReactNode } from 'react'

interface PerStepOverflowMenuProps {
  setShowPerStepOverflowMenu: (showPerStepOverflowMenu: boolean) => void
  setMilliSecondsPerFrame: (secondsPerFrame: number) => void
  useSpeedMultiplier?: boolean
}

const PER_STEP_OPTIONS = [0.25, 0.5, 1, 2, 3]

function formatSpeedMultiplier(seconds: number): string {
  const multiplier = seconds > 0 ? 1 / seconds : 1
  return `${Number(multiplier.toFixed(2))}x`
}

export function PerStepOverflowMenu(
  props: PerStepOverflowMenuProps
): ReactNode {
  const { t } = useTranslation('protocol_visualization')
  const {
    setShowPerStepOverflowMenu,
    setMilliSecondsPerFrame,
    useSpeedMultiplier = false,
  } = props
  const perStepOverflowWrapperRef = useOnClickOutside<HTMLDivElement>({
    onClickOutside: () => {
      setShowPerStepOverflowMenu(false)
    },
  })

  const handleClick = (seconds: number): void => {
    setMilliSecondsPerFrame(seconds * 1000)
    setShowPerStepOverflowMenu(false)
  }

  return (
    <div ref={perStepOverflowWrapperRef} className={styles.container}>
      <MenuList>
        {PER_STEP_OPTIONS.map(seconds => (
          <MenuItem
            key={seconds}
            onClick={() => {
              handleClick(seconds)
            }}
          >
            {useSpeedMultiplier
              ? formatSpeedMultiplier(seconds)
              : t('seconds_per_step', { seconds })}
          </MenuItem>
        ))}
      </MenuList>
    </div>
  )
}
