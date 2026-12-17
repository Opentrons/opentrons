import styles from './holiday.module.css'

import type { ReactNode } from 'react'

export function Snowflakes(): ReactNode {
  return (
    <div className={styles.snowflakes}>
      <div className={`${styles.snow_sway} ${styles.snow_sway_far}`}>
        <div className={`${styles.snow_layer} ${styles.snow_layer_far}`} />
      </div>
      <div className={`${styles.snow_sway} ${styles.snow_sway_near}`}>
        <div className={`${styles.snow_layer} ${styles.snow_layer_near}`} />
      </div>
    </div>
  )
}
