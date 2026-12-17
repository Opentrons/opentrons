import styles from './holiday.module.css'
import { Snowflakes } from './Snowflakes'

import type { ReactNode } from 'react'

export function GrabbingPrize(): ReactNode {
  return (
    <div className={styles.background}>
      <div className={styles.instructions_container}>
        <p className={styles.instructions}>Grabbing your prize!</p>
        <p className={styles.instructions}>Good luck!</p>
      </div>
      <Snowflakes />
    </div>
  )
}
