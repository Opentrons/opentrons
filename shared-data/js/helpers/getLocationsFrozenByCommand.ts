import {
  FLEX_STACKER_MODULE_TYPE,
  TC_MODULE_LOCATION_OT3,
  THERMOCYCLER_MODULE_V1,
  THERMOCYCLER_MODULE_V2,
} from '../constants'
import { getModuleType } from '../modules'
import { getSlotDisplayNameFromAAWithFakes } from './deckConfiguration/getVisualSlotFrom'
import {
  getLocationNameFromLocationSequence,
  getStackerLocationFromSlotName,
} from './startingDeckLocationNames'

import type {
  InStackerHopperLocation,
  LabwareLocation,
  LabwareLocationSequence,
  OnDeckLabwareLocation,
  RunTimeCommand,
} from '../../protocol'
import type { LoadedModule } from '../types'
import type { StackItem } from './getStackedItemsOnStartingDeck'

// the stacks accumulated so far, by location
interface StacksByLocation {
  [location: string]: { stack: StackItem[] }
}

// Commands that physically interact with a specific labware (via params.labwareId). Once one has
// run, a different labware loaded at the same location would change what the command acted on,
// so that labware must have been placed there after this command.
// This includes commands that only probe or touch the labware, not just those that change it.
const COMMANDS_INTERACTING_WITH_LABWARE = new Set<string>([
  'aspirate',
  'aspirateWhileTracking',
  'dispense',
  'dispenseWhileTracking',
  'blowout',
  'pressureDispense',
  'pickUpTip',
  'dropTip',
  'touchTip',
  'liquidProbe',
  'tryLiquidProbe',
  'sealPipetteToTip',
  'unsealPipetteFromTip',
  'moveToWell',
])

// Module commands that don't change the state of the module: they wait on or read from it,
// are not tied to a deck location, or configure a stacker the way a load command would.
const NON_DESTRUCTIVE_MODULE_COMMANDS = new Set<string>([
  'loadModule',
  'identifyModule',
  'temperatureModule/waitForTemperature',
  'thermocycler/waitForBlockTemperature',
  'thermocycler/waitForLidTemperature',
  'thermocycler/awaitProfileComplete',
  'heaterShaker/waitForTemperature',
  'absorbanceReader/read',
  'flexStacker/setStoredLabware',
  'flexStacker/setStoredLabwareItems',
])

// The location a module occupies. For a flex stacker this is its hopper.
function getLocationFromModuleId(
  moduleId: string,
  loadedModules: LoadedModule[]
): string | null {
  const module = loadedModules.find(lm => lm.id === moduleId)
  if (module == null) return null
  if (getModuleType(module.model) === FLEX_STACKER_MODULE_TYPE) {
    return getStackerLocationFromSlotName(module.location.slotName)
  }
  if (
    module.model === THERMOCYCLER_MODULE_V1 ||
    module.model === THERMOCYCLER_MODULE_V2
  ) {
    return TC_MODULE_LOCATION_OT3
  }
  return module.location.slotName
}

// Finds the location whose stack contains the given labware (or lid).
// `stacks` holds every labware loaded so far at its starting location. A labware that was later
// moved is still found there, and the move itself froze its destination.
// Off deck labware has no location to freeze: it either was loaded late onto a frozen location,
// or only reaches the deck through a move, and either way the location is already frozen.
function getLocationFromLabwareId(
  labwareId: string,
  stacks: StacksByLocation
): string | null {
  const entry = Object.entries(stacks).find(
    ([location, { stack }]) =>
      location !== 'offDeck' &&
      stack.some(
        item =>
          'labwareId' in item &&
          (item.labwareId === labwareId || item.lidId === labwareId)
      )
  )
  return entry?.[0] ?? null
}

// like getLocationNameFromLocationSequence, but also resolves flex stacker hoppers
function getLocationFromSequence(
  sequence: LabwareLocationSequence,
  loadedModules: LoadedModule[]
): string | null {
  const hopper = sequence.find(
    (component): component is InStackerHopperLocation =>
      component.kind === 'inStackerHopper'
  )
  return hopper != null
    ? getLocationFromModuleId(hopper.moduleId, loadedModules)
    : getLocationNameFromLocationSequence(sequence, loadedModules)
}

// for when there is no location sequence to use, e.g. the destination of a command with no result
function getLocationFromLabwareLocation(
  location: LabwareLocation | OnDeckLabwareLocation,
  loadedModules: LoadedModule[],
  stacks: StacksByLocation
): string | null {
  if (typeof location === 'string') return null
  if ('slotName' in location) return location.slotName
  if ('addressableAreaName' in location) {
    return getSlotDisplayNameFromAAWithFakes(location.addressableAreaName)
  }
  if ('moduleId' in location) {
    return getLocationFromModuleId(location.moduleId, loadedModules)
  }
  return getLocationFromLabwareId(location.labwareId, stacks)
}

/**
 * Maps a command to the list of locations that should be considered 'frozen' once it has run.
 * A location is frozen if a command has interacted with it destructively, i.e. changed the state of
 * the deck at that location, or acted on the labware or module there. Any labware loaded there by a
 * later load command was necessarily placed there mid-protocol and was not part of the starting
 * deck, and cannot be considered stacked on what was there before.
 *
 * Load commands (loadLabware, loadLidStack) are intentionally ignored, as they populate locations
 * rather than freeze them.
 *
 * Expects to be called on commands in protocol order, with `stacks` being the stacks built from all
 * of the commands before this one.
 *
 * Destructive commands:
 * - moveLabware: origin (labware leaves) and destination (labware arrives)
 * - unsafe/placeLabware: destination
 * - commands that act on a labware, whether they change it or just probe it (aspirate, dispense,
 *   blowout, pressureDispense, pickUpTip, dropTip, touchTip, liquidProbe, tryLiquidProbe,
 *   sealPipetteToTip, unsealPipetteFromTip, moveToWell, and the while-tracking variants):
 *   the location of the labware acted on
 * - moveToAddressableAreaForDropTip: the addressable area tips are dropped into
 * - any module command that changes module state (activating, deactivating, latching, engaging,
 *   opening/closing lids, etc.): the location of the module
 * - flex stacker commands (retrieve, store, empty, fill, latch/shuttle commands): the stacker hopper,
 *   plus the shuttle and origin locations labware moves between
 *
 * Non-destructive commands, which freeze nothing:
 * - setup commands (loadPipette, loadModule, loadLiquid, setTipState, reloadLabware, loadLid, ...)
 * - movement not directed at a labware (moveToSlot, moveToAddressableArea, moveToCoordinates,
 *   moveRelative, home, retractAxis, savePosition, robot/*)
 * - read-only or waiting commands (module waitFor*, getTipPresence, getNextTip, ...)
 * - timing, annotation, incidental, concurrent, calibration and device capture commands
 * - in-place pipetting commands (aspirateInPlace, etc.) as they have no labware or location param.
 *   They operate where the previous command left the pipette, which already froze that location.
 *
 * @param stacks the stacks (by location) accumulated so far, used to find the location of a labware
 * that a command references only by labwareId.
 * @returns unique location names, in the same naming scheme as the keys of the starting deck
 * (slot names, thermocycler location, or 'STACKER <column>' for flex stacker hoppers)
 */
export function getLocationsFrozenByCommand(
  command: RunTimeCommand,
  loadedModules: LoadedModule[],
  stacks: StacksByLocation
): string[] {
  const locations: Array<string | null> = []
  // location sequences of labware affected by the command, where the command reports them
  const sequences: Array<LabwareLocationSequence | null | undefined> = []

  switch (command.commandType) {
    case 'moveLabware': {
      const { result, params } = command
      sequences.push(
        result?.originLocationSequence,
        result?.immediateDestinationLocationSequence,
        result?.eventualDestinationLocationSequence
      )
      locations.push(
        getLocationFromLabwareLocation(
          params.newLocation,
          loadedModules,
          stacks
        )
      )
      break
    }
    case 'unsafe/placeLabware':
      locations.push(
        getLocationFromLabwareLocation(
          command.params.location,
          loadedModules,
          stacks
        )
      )
      break
    case 'moveToAddressableAreaForDropTip':
      locations.push(
        getSlotDisplayNameFromAAWithFakes(command.params.addressableAreaName)
      )
      break
    case 'flexStacker/retrieve': {
      const { result } = command
      sequences.push(
        result?.originalPrimaryLocationSequence,
        result?.primaryLocationSequence,
        result?.originalAdapterLocationSequence,
        result?.adapterLocationSequence,
        result?.originalLidLocationSequence,
        result?.lidLocationSequence
      )
      break
    }
    case 'flexStacker/store': {
      const { result } = command
      sequences.push(
        result?.primaryOriginLocationSequence,
        result?.adapterOriginLocationSequence,
        result?.lidOriginLocationSequence,
        result?.eventualDestinationLocationSequence
      )
      break
    }
    case 'flexStacker/empty': {
      const { result } = command
      sequences.push(
        ...(result?.originalPrimaryLabwareLocationSequences ?? []),
        ...(result?.originalAdapterLabwareLocationSequences ?? []),
        ...(result?.originalLidLabwareLocationSequences ?? [])
      )
      break
    }
  }

  // any command acting on a labware freezes that labware's location
  if (
    COMMANDS_INTERACTING_WITH_LABWARE.has(command.commandType) &&
    'labwareId' in command.params
  ) {
    locations.push(getLocationFromLabwareId(command.params.labwareId, stacks))
  }

  // any command acting on a module freezes that module's location. This includes all
  // flex stacker commands, which freeze the stacker hopper
  if (
    !NON_DESTRUCTIVE_MODULE_COMMANDS.has(command.commandType) &&
    !command.commandType.startsWith('calibration/') &&
    'moduleId' in command.params &&
    typeof command.params.moduleId === 'string'
  ) {
    locations.push(
      getLocationFromModuleId(command.params.moduleId, loadedModules)
    )
  }

  sequences.forEach(sequence => {
    if (sequence != null) {
      locations.push(getLocationFromSequence(sequence, loadedModules))
    }
  })

  return Array.from(
    new Set(
      locations.filter((location): location is string => location != null)
    )
  )
}
