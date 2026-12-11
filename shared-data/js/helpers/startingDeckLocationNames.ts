import {
  TC_MODULE_LOCATION_OT3,
  THERMOCYCLER_MODULE_V1,
  THERMOCYCLER_MODULE_V2,
} from '../constants'
import { getCutoutDisplayName } from '../fixtures'
import { getSlotDisplayNameFromAAWithFakes } from './deckConfiguration/getVisualSlotFrom'

import type { AddressableAreaName, CutoutId } from '../../deck'
import type {
  LabwareLocationSequence,
  OnAddressableAreaLocationSequenceComponent,
  OnCutoutFixtureLocationSequenceComponent,
} from '../../protocol'
import type { LoadedModule } from '../types'

export function getStackerLocationFromSlotName(slotName: string): string {
  return `STACKER ${slotName.charAt(0)}`
}

export function getLocationPartsFromSequence(seq: LabwareLocationSequence): {
  cutoutId: string | undefined
  addressableArea: AddressableAreaName | undefined
} {
  return {
    cutoutId: seq.find(
      (i): i is OnCutoutFixtureLocationSequenceComponent =>
        i.kind === 'onCutoutFixture'
    )?.cutoutId,
    addressableArea: seq.find(
      (i): i is OnAddressableAreaLocationSequenceComponent =>
        i.kind === 'onAddressableArea'
    )?.addressableAreaName,
  }
}

export function getLocationNameFromLocationSequence(
  locationSequence: LabwareLocationSequence,
  loadedModules: LoadedModule[]
): string | null {
  const { cutoutId, addressableArea } =
    getLocationPartsFromSequence(locationSequence)
  const isOnThermocycler = locationSequence.some(sequenceItem => {
    return (
      sequenceItem.kind === 'onModule' &&
      !!loadedModules.find(module => {
        return (
          module.id === sequenceItem.moduleId &&
          (module.model === THERMOCYCLER_MODULE_V1 ||
            module.model === THERMOCYCLER_MODULE_V2)
        )
      })
    )
  })
  if (isOnThermocycler) {
    return TC_MODULE_LOCATION_OT3
  }
  if (cutoutId == null && addressableArea == null) {
    return null
  }
  return addressableArea != null
    ? getSlotDisplayNameFromAAWithFakes(addressableArea)
    : getCutoutDisplayName(cutoutId as CutoutId)
}
