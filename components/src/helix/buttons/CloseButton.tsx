import clsx from 'clsx'

import { Icon } from '../../helix/icons'
import styles from './closebutton.module.css'

import type { ReactNode, ComponentProps } from 'react'

interface CloseButtonProps {
  onClose: () => void
  /* optional to support with differnt size */
  size?: ComponentProps<typeof Icon>['size']
  /* optional for special need */
  ariaLabel?: string
  /* optional for flexibility */
  className?: string
}

export function CloseButton(props: CloseButtonProps): ReactNode {
  const { onClose, size = '1.5rem', ariaLabel = 'Close', className } = props

  return (
    <button
      type="button"
      className={clsx(styles.button_container, className)}
      onClick={onClose}
      aria-label={ariaLabel}
    >
      <Icon name="close" size={size} />
    </button>
  )
}
