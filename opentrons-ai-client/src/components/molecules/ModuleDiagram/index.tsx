import { clsx } from 'clsx'

import {
  ABSORBANCE_READER_TYPE,
  ABSORBANCE_READER_V1,
  FLEX_STACKER_MODULE_TYPE,
  FLEX_STACKER_MODULE_V1,
  HEATERSHAKER_MODULE_TYPE,
  HEATERSHAKER_MODULE_V1,
  MAGNETIC_BLOCK_TYPE,
  MAGNETIC_BLOCK_V1,
  MAGNETIC_MODULE_TYPE,
  MAGNETIC_MODULE_V1,
  MAGNETIC_MODULE_V2,
  TEMPERATURE_MODULE_TYPE,
  TEMPERATURE_MODULE_V1,
  TEMPERATURE_MODULE_V2,
  THERMOCYCLER_MODULE_TYPE,
  THERMOCYCLER_MODULE_V1,
  THERMOCYCLER_MODULE_V2,
  VACUUM_MODULE_TYPE,
  VACUUM_MODULE_V1,
} from '@opentrons/shared-data'

import flex_plate_reader from '/ai-client/assets/images/modules/flex_plate_reader.png'
import flex_stacker from '/ai-client/assets/images/modules/flex_stacker_no_labware.png'
import heater_shaker_module_transparent from '/ai-client/assets/images/modules/heater_shaker_module_transparent.png'
import magdeck_gen1 from '/ai-client/assets/images/modules/magdeck_gen1.png'
import magdeck_gen2 from '/ai-client/assets/images/modules/magdeck_gen2.png'
import mag_block from '/ai-client/assets/images/modules/MagneticBlock_GEN1_HERO.png'
import temp_deck_gen_2_transparent from '/ai-client/assets/images/modules/temp_deck_gen_2_transparent.png'
import tempdeck_gen1 from '/ai-client/assets/images/modules/tempdeck_gen1.png'
import thermocycler from '/ai-client/assets/images/modules/thermocycler.png'
import thermocycler_gen2 from '/ai-client/assets/images/modules/thermocycler_gen2.png'
import vacuum_module_gen1 from '/ai-client/assets/images/modules/vacuum_module_v1.png'

import styles from './modulediagram.module.css'

import type { ModuleModel, ModuleType } from '@opentrons/shared-data'

interface ModuleDiagramProps {
  type: ModuleType
  model: ModuleModel
}

type ModuleImg = {
  [type in ModuleType]: {
    [model in ModuleModel]?: string
  }
}

const MODULE_IMG_BY_TYPE: ModuleImg = {
  [MAGNETIC_MODULE_TYPE]: {
    [MAGNETIC_MODULE_V1]: magdeck_gen1,
    [MAGNETIC_MODULE_V2]: magdeck_gen2,
  },
  [TEMPERATURE_MODULE_TYPE]: {
    [TEMPERATURE_MODULE_V1]: tempdeck_gen1,
    [TEMPERATURE_MODULE_V2]: temp_deck_gen_2_transparent,
  },
  [THERMOCYCLER_MODULE_TYPE]: {
    [THERMOCYCLER_MODULE_V1]: thermocycler,
    [THERMOCYCLER_MODULE_V2]: thermocycler_gen2,
  },
  [HEATERSHAKER_MODULE_TYPE]: {
    [HEATERSHAKER_MODULE_V1]: heater_shaker_module_transparent,
  },
  [MAGNETIC_BLOCK_TYPE]: {
    [MAGNETIC_BLOCK_V1]: mag_block,
  },
  [ABSORBANCE_READER_TYPE]: {
    [ABSORBANCE_READER_V1]: flex_plate_reader,
  },
  [FLEX_STACKER_MODULE_TYPE]: {
    [FLEX_STACKER_MODULE_V1]: flex_stacker,
  },
  [VACUUM_MODULE_TYPE]: {
    [VACUUM_MODULE_V1]: vacuum_module_gen1,
  },
}

export function ModuleDiagram({
  type,
  model,
}: ModuleDiagramProps): JSX.Element {
  const imageSrc = MODULE_IMG_BY_TYPE[type][model]
  const isFlexStacker = type === FLEX_STACKER_MODULE_TYPE

  return (
    <img
      className={clsx({
        [styles.flex_stacker_image]: isFlexStacker,
        [styles.image]: !isFlexStacker,
      })}
      src={imageSrc}
      alt={type}
    />
  )
}
