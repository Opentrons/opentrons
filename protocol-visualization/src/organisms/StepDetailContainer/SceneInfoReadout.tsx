import { useTranslation } from 'react-i18next'

import styles from './stepdetailcontainer.module.css'

import type { ReactNode } from 'react'
import type { StepSceneInfo } from '../Deck3D/geometry/sceneInfo'

interface SceneInfoReadoutProps {
  info: StepSceneInfo
}

const formatMm = (value: number): string => `${value.toFixed(1)} mm`

/**
 * Numbers for the step, computed from the same motion the 3D view plays.
 * Rows with no value for this step are left out.
 */
export function SceneInfoReadout({ info }: SceneInfoReadoutProps): ReactNode {
  const { t } = useTranslation('protocol_visualization')
  const rows: Array<[string, string]> = []

  if (info.mount != null) {
    rows.push([
      t('scene_mount'),
      info.mount === 'left' ? t('left_mount') : t('right_mount'),
    ])
  }
  if (info.gantry != null) {
    const { x, y, z } = info.gantry
    rows.push([
      t('scene_gantry'),
      `X ${x.toFixed(1)} · Y ${y.toFixed(1)} · Z ${z.toFixed(1)} mm`,
    ])
  }
  rows.push([
    t('scene_tip'),
    info.hasTip ? t('tip_attached') : t('tip_not_attached'),
  ])
  if (info.heightAboveWellBottomMm != null) {
    rows.push([
      t('scene_height_above_well'),
      formatMm(info.heightAboveWellBottomMm),
    ])
  }
  if (info.immersionDepthMm != null) {
    rows.push([
      t('scene_immersion'),
      info.immersionDepthMm > 0
        ? t('scene_below_surface', { depth: formatMm(info.immersionDepthMm) })
        : t('scene_above_surface', {
            depth: formatMm(-info.immersionDepthMm),
          }),
    ])
  }
  if (info.liquidHeightMm != null) {
    rows.push([t('scene_liquid_height'), formatMm(info.liquidHeightMm)])
  }
  if (info.travelDistanceMm > 0) {
    rows.push([t('scene_travel'), formatMm(info.travelDistanceMm)])
  }
  rows.push([
    t('scene_move_time'),
    t('scene_seconds', { seconds: (info.estimatedMoveMs / 1000).toFixed(1) }),
  ])

  return (
    <div className={styles.readout} data-testid="scene-info-readout">
      <p className={styles.readout_title}>{t('scene_info_title')}</p>
      {rows.map(([label, value]) => (
        <p key={label}>
          {label}: {value}
        </p>
      ))}
    </div>
  )
}
