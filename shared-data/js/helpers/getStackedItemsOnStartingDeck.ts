import {
  FLEX_STACKER_MODULE_TYPE,
  SPAN7_8_10_11_SLOT,
  TC_MODULE_LOCATION_OT2,
  TC_MODULE_LOCATION_OT3,
  THERMOCYCLER_MODULE_V1,
  THERMOCYCLER_MODULE_V2,
  VACUUM_MODULE_DOCK_A4_ADDRESSABLE_AREA,
  VACUUM_MODULE_TYPE,
} from '../constants'
import { getCutoutDisplayName } from '../fixtures'
import { getModuleType } from '../modules'
import { getSlotDisplayNameFromAAWithFakes } from './deckConfiguration/getVisualSlotFrom'
import { getLabwareDefinitionsByURIForProtocol } from './getLabwareDefinitionsByURIForProtocol'
import { getLabwareDefURI } from './getLabwareDefURI'
import { getLiquidsByIdForLabware } from './getLiquidsByIdForLabware'
import { locationIsOnLabware } from './symbolicPositionHelpers'

import type { AddressableAreaName, CutoutId } from '../../deck'
import type {
  FlexStackerFillRunTimeCommand,
  FlexStackerSetStoredLabwareRunTimeCommand,
  LoadLabwareRunTimeCommand,
  LoadLidParams,
  LoadLidRunTimeCommand,
  LoadLidStackRunTimeCommand,
  OnAddressableAreaLocationSequenceComponent,
  OnCutoutFixtureLocationSequenceComponent,
  LabwareLocationSequence,
  RunTimeCommand,
} from '../../protocol'
import type {
  LabwareDefinitionsByURI,
  LoadedLabware,
  LoadedModule,
  ModuleModel,
} from '../types'
import type { LabwareByLiquidId } from './getLabwareInfoByLiquidId'

export interface LabwareInStack {
  definitionUri: string
  displayName: string
  labwareId: string
  lidId?: string
  lidDisplayName?: string
}
export interface ModuleInStack {
  moduleModel: ModuleModel
  moduleId: string
  moduleSlotName: string
}

export type StackItem = LabwareInStack | ModuleInStack

export interface StackedItemsOnDeck {
  [location: string]: StackItem[][]
}

interface StackAtLocation {
  frozen: boolean
  stack: StackItem[]
}

interface NewStackedItemsOnDeck {
  [location: string]: StackAtLocation
}

interface LoadLidOnLabwareParams extends Omit<LoadLidParams, 'location'> {
  location: {
    labwareId: string
  }
}
interface LoadLidOnLabwareCommand extends Omit<
  LoadLidRunTimeCommand,
  'params'
> {
  params: LoadLidOnLabwareParams
}

export interface LabwareLiquidRenderInfo extends LabwareInStack {
  quantity: number
  liquids: number
}

// get ID of StackItem of arbitrary type
const getStackItemId = (item: StackItem): string =>
  'labwareId' in item ? item.labwareId : item.moduleId

// true if newStack is strictly longer than existingStack and its tail matches existingStack
const getIsExtensionOfExistingStack = (
  newStack: StackItem[],
  existingStack: StackItem[]
): boolean => {
  if (existingStack.length >= newStack.length) {
    return false
  }
  const newStackTail = newStack.slice(newStack.length - existingStack.length)
  return newStackTail.every(
    (item, i) => getStackItemId(item) === getStackItemId(existingStack[i])
  )
}

export function getStackerLocationFromSlotName(slotName: string): string {
  return `STACKER ${slotName.charAt(0)}`
}

function getLocationPartsFromSequence(seq: LabwareLocationSequence): {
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

function getLocationNameFromLocationSequence(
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

function getStackFromLocationSequence(
  locationSequence: LabwareLocationSequence,
  baseLabware: LabwareInStack[],
  loadedLabware: LoadedLabware[],
  loadedModules: LoadedModule[],
  labwareDefinitions: LabwareDefinitionsByURI
): StackItem[] {
  const { addressableArea } = getLocationPartsFromSequence(locationSequence)
  return locationSequence.reduce<StackItem[]>((sequenceAcc, sequenceItem) => {
    if (sequenceItem.kind === 'onLabware') {
      const labware = loadedLabware.find(lw => lw.id === sequenceItem.labwareId)
      if (labware == null) return sequenceAcc
      const labwareDef = labwareDefinitions[labware.definitionUri]
      const labwareStackItem: LabwareInStack = {
        definitionUri: labware.definitionUri,
        displayName: labware.displayName ?? labwareDef.metadata.displayName,
        labwareId: sequenceItem.labwareId,
      }
      const lid =
        sequenceItem.lidId != null
          ? loadedLabware.find(lw => lw.id === sequenceItem.lidId)
          : null
      if (sequenceItem.lidId != null && lid != null) {
        const lidDef = labwareDefinitions[lid.definitionUri]
        labwareStackItem.lidDisplayName = lidDef.metadata.displayName
        labwareStackItem.lidId = sequenceItem.lidId
      }
      sequenceAcc.push(labwareStackItem)
      return sequenceAcc
    } else if (sequenceItem.kind === 'onModule') {
      const module = loadedModules.find(
        lm =>
          lm.id === sequenceItem.moduleId &&
          getModuleType(lm.model) !== FLEX_STACKER_MODULE_TYPE &&
          !(
            getModuleType(lm.model) === VACUUM_MODULE_TYPE &&
            addressableArea === VACUUM_MODULE_DOCK_A4_ADDRESSABLE_AREA
          )
      )
      if (module == null) return sequenceAcc
      const moduleStackItem: ModuleInStack = {
        moduleId: sequenceItem.moduleId,
        moduleModel: module.model,
        moduleSlotName: module.location.slotName,
      }
      sequenceAcc.push(moduleStackItem)
    }
    return sequenceAcc
  }, baseLabware)
}

const VACUUM_MODULE_DOCK_QUIRK = 'vacuumModuleDock'

interface VacuumStackParts {
  above: StackItem[]
  collar: StackItem | null
  below: StackItem[]
}

/**
 * Merges two stacks at the same vacuum module location (A3) into one stack.
 * Stacks are ordered top-first. Each stack is split around the vacuum collar into
 * - above: items on top of the collar
 * - below: items inside the collar plus the rest of the stack (the module)
 * A stack with no collar is treated as entirely "below" (an interior stack).
 *
 * The stacks are compatible if
 * - at least one stack contains the collar, and if both do, it is the same collar
 * - at most one stack has items on top of the collar
 * - the "below" parts do not conflict: one must be a tail of the other
 * e.g. [collar, module] + [plate, module] => [collar, plate, module]
 * e.g. [collar, plate, module] + [A, collar, module] => [A, collar, plate, module]
 * Returns the merged stack, or null if the stacks are not compatible.
 */
function getValidVacuumStackCombination(
  stack: StackItem[],
  existingStack: StackItem[],
  labwareDefinitions: LabwareDefinitionsByURI
): StackItem[] | null {
  const isCollar = (item: StackItem): boolean =>
    'labwareId' in item &&
    labwareDefinitions[item.definitionUri]?.parameters.quirks?.includes(
      VACUUM_MODULE_DOCK_QUIRK
    ) === true

  const splitAroundCollar = (items: StackItem[]): VacuumStackParts => {
    const collarIndex = items.findIndex(isCollar)
    return collarIndex === -1
      ? { above: [], collar: null, below: items }
      : {
          above: items.slice(0, collarIndex),
          collar: items[collarIndex],
          below: items.slice(collarIndex + 1),
        }
  }

  const newParts = splitAroundCollar(stack)
  const existingParts = splitAroundCollar(existingStack)

  const collar = newParts.collar ?? existingParts.collar
  // at least one stack must contain the collar
  if (collar == null) return null
  // if both contain a collar, it must be the same one
  if (
    newParts.collar != null &&
    existingParts.collar != null &&
    getStackItemId(newParts.collar) !== getStackItemId(existingParts.collar)
  ) {
    return null
  }

  // only one labware can sit on the collar
  if (newParts.above.length > 0 && existingParts.above.length > 0) return null
  const above = newParts.above.length > 0 ? newParts.above : existingParts.above

  // the stacks below the collar must not conflict: the shorter must be a tail of the longer
  const [longerBelow, shorterBelow] =
    newParts.below.length >= existingParts.below.length
      ? [newParts.below, existingParts.below]
      : [existingParts.below, newParts.below]
  const offset = longerBelow.length - shorterBelow.length
  const belowIsCompatible = shorterBelow.every(
    (item, i) =>
      getStackItemId(item) === getStackItemId(longerBelow[offset + i])
  )
  if (!belowIsCompatible) return null

  return [...above, collar, ...longerBelow]
}

function placeStackAtLocation(
  acc: NewStackedItemsOnDeck,
  location: string,
  stack: StackItem[],
  labwareDefinitions: LabwareDefinitionsByURI
): NewStackedItemsOnDeck {
  // if location is empty and not frozen, add the stack there
  if (acc[location] == null) {
    return { ...acc, [location]: { stack, frozen: false } }
  }
  const { stack: existingStack, frozen: locationFrozen } = acc[location]
  // If the location is frozen, this must be a late load command. add this stack off deck instead
  if (locationFrozen) {
    return {
      ...acc,
      offDeck: {
        stack: [...(acc.offDeck?.stack ?? []), ...stack],
        frozen: false,
      },
    }
  }
  // unlikely but for completeness. unfrozen & empty stack but defined in the object for some reason.
  if (existingStack == null || existingStack.length === 0) {
    return { ...acc, [location]: { stack, frozen: false } }
  }
  // not frozen, and has existing non-empty stack
  // check if stacks are compatible,
  // e.g. existingStack = module + adapter, stack = module + adapter + labware
  if (getIsExtensionOfExistingStack(stack, existingStack)) {
    return { ...acc, [location]: { stack, frozen: false } }
  }
  // check if one stack is inside a vacuum collar and the other is on top of a vacuum collar
  const vacuumMerge = getValidVacuumStackCombination(
    stack,
    existingStack,
    labwareDefinitions
  )
  if (vacuumMerge != null) {
    return {
      ...acc,
      [location]: { stack: vacuumMerge, frozen: false },
    }
  }
  // here, something strange has happened.
  // A stack exists already at this location, but a load command has created an incompatible stack at the same location
  // the location isnt frozen (which could indicate a valid move and late load combination)
  // the protocol is likely invalid or doing something extremely strange.
  // In this case, we keep the existing stack at the location, add the new stack offdeck, and freeze the location
  // If we didn't freeze it, later loads could create inconsistent deck states.
  return {
    ...acc,
    [location]: { stack: existingStack, frozen: true },
    offDeck: {
      stack: [...(acc.offDeck.stack ?? []), ...stack],
      frozen: false,
    },
  }
}

function getLocationsFrozenByCommand(command: RunTimeCommand): string[] {}

/**
 * This function parses all commands that load labware in reverse order and makes a map of
 * shape [location]: ordered list of stacked items in slot at the start of a protocol, returning
 * exactly one array per utilized slot in the starting deck state
 * with an additional list for all off deck items
 * @param commands
 * @param loadedLabware
 * @param loadedModules
 * @returns [location]: StackItem[] where location is a slot name, 'offDeck', or a hopper location 'STACKER A(column)'
 */

export function getStackedItemsOnStartingDeck(
  commands: RunTimeCommand[],
  loadedLabware: LoadedLabware[],
  loadedModules: LoadedModule[]
): StackedItemsOnDeck {
  const labwareDefinitions = getLabwareDefinitionsByURIForProtocol(commands)
  const loadLidCommands = commands.filter(
    (command): command is LoadLidOnLabwareCommand =>
      command.commandType === 'loadLid' &&
      locationIsOnLabware(command.params.location)
  )

  const stacks = commands.reduce<NewStackedItemsOnDeck>(
    (
      acc: NewStackedItemsOnDeck,
      command: RunTimeCommand
    ): NewStackedItemsOnDeck => {
      if (command.commandType === 'loadLabware') {
        const commandLocation = command.params.location
        if (commandLocation === 'systemLocation') {
          return acc
        }
        // if labware is off deck, add its items off deck
        if (commandLocation === 'offDeck' && command.result != null) {
          const labware = getLabwareFromCommand(command, loadLidCommands)
          if (!labware) return acc
          return {
            ...acc,
            offDeck: {
              stack: [...(acc.offDeck?.stack ?? []), labware],
              frozen: false,
            },
          }
        }
        if (command.result?.locationSequence != null) {
          const location = getLocationNameFromLocationSequence(
            command.result.locationSequence,
            loadedModules
          )
          if (location == null) return acc
          const topLabware = getLabwareFromCommand(command, loadLidCommands)
          if (topLabware == null) return acc
          const stack = getStackFromLocationSequence(
            command.result.locationSequence,
            [topLabware],
            loadedLabware,
            loadedModules,
            labwareDefinitions
          )
          return placeStackAtLocation(acc, location, stack, labwareDefinitions)
        }
        // no location sequence for some reason.
        return acc
      }
      if (command.commandType === 'loadLidStack') {
        if (command.params.location === 'systemLocation') {
          return acc
        }
        if (command.params.location === 'offDeck') {
          if (command.result?.definition == null) {
            return acc
          }
          const { definition } = command.result
          const definitionUri = getLabwareDefURI(definition)
          const newLids = command.result.labwareIds.map(labwareId => ({
            labwareId,
            definitionUri,
            displayName: command.result?.definition?.metadata.displayName ?? '',
          }))
          return {
            ...acc,
            offDeck: {
              stack: [...(acc.offDeck?.stack ?? []), ...newLids],
              frozen: false,
            },
          }
        }
        if (
          command.result != null &&
          command.result.stackLocationSequence != null &&
          command.result.definition != null
        ) {
          const { stackLocationSequence: locationSequence, definition } =
            command.result

          const location = getLocationNameFromLocationSequence(
            locationSequence,
            loadedModules
          )
          if (location == null) {
            return acc
          }
          const definitionUri = getLabwareDefURI(definition)
          const lidsArray: LabwareInStack[] = command.result.labwareIds
            .toReversed()
            .map(lidId => {
              return {
                labwareId: lidId,
                definitionUri,
                displayName:
                  command.result?.definition?.metadata.displayName ?? '',
              }
            })
          const stack = getStackFromLocationSequence(
            locationSequence,
            lidsArray,
            loadedLabware,
            loadedModules,
            labwareDefinitions
          )
          return placeStackAtLocation(acc, location, stack, labwareDefinitions)
        }
        // result, location sequence, or definitions are null
        return acc
      }

      return acc
    },
    {}
  )

  // Accumulate every stack with a unique key. Diverging stacks at the
  // same location each get their own entry, and we merge if necessary.
  const rawStacks = commands
    .filter(
      (
        command
      ): command is LoadLabwareRunTimeCommand | LoadLidStackRunTimeCommand =>
        ['loadLabware', 'loadLidStack'].includes(command.commandType)
    )
    .toReversed()
    .reduce<StackedItemsOnDeck>((acc, command) => {
      let stackFromCommand: StackItem[] = []
      let location = ''
      if (command.params.location === 'systemLocation') return acc
      else if (
        command.params.location === 'offDeck' &&
        command.result != null
      ) {
        const existingItems = acc.offDeck?.[0] ?? []
        if (command.commandType === 'loadLabware') {
          return {
            ...acc,
            offDeck: [[...existingItems, offDeckItem]],
          }
        } else if (
          command.commandType === 'loadLidStack' &&
          command.result?.definition != null
        ) {
          const newLids = command.result.labwareIds.map(labwareId => ({
            labwareId,
            definitionUri: getLabwareDefURI(command.result?.definition!),
            displayName: command.result?.definition?.metadata.displayName ?? '',
          }))
          return {
            ...acc,
            offDeck: [[...existingItems, ...newLids]],
          }
        }
        return acc
      } else if (
        command.commandType === 'loadLabware' &&
        command.result?.locationSequence != null
      ) {
        const locationSequence = command.result.locationSequence
        const cutoutId = locationSequence.find(
          (
            sequenceItem
          ): sequenceItem is OnCutoutFixtureLocationSequenceComponent =>
            sequenceItem.kind === 'onCutoutFixture'
        )?.cutoutId
        const addressableArea = locationSequence.find(
          (
            sequenceItem
          ): sequenceItem is OnAddressableAreaLocationSequenceComponent =>
            sequenceItem.kind === 'onAddressableArea'
        )?.addressableAreaName
        if (cutoutId == null && addressableArea == null) return acc
        location =
          addressableArea != null
            ? getSlotDisplayNameFromAAWithFakes(addressableArea)
            : getCutoutDisplayName(cutoutId as CutoutId)

        const topLabware: LabwareInStack = {
          labwareId: command.result.labwareId,
          definitionUri: getLabwareDefURI(command.result.definition),
          displayName:
            command.params.displayName ??
            command.result.definition.metadata.displayName,
        }
        const lidCommand = loadLidCommands.find(
          lidCommand =>
            lidCommand.params.location.labwareId === command.result?.labwareId
        )
        topLabware.lidDisplayName =
          lidCommand?.result != null
            ? lidCommand.result.definition.metadata.displayName
            : undefined
        topLabware.lidId =
          lidCommand?.result != null ? lidCommand.result.labwareId : undefined

        stackFromCommand = locationSequence.reduce<StackItem[]>(
          (sequenceAcc, sequenceItem) => {
            if (sequenceItem.kind === 'onLabware') {
              const labware = loadedLabware.find(
                lw => lw.id === sequenceItem.labwareId
              )
              if (labware == null) return sequenceAcc
              const labwareDef = labwareDefinitions[labware.definitionUri]
              const labwareStackItem: LabwareInStack = {
                definitionUri: labware.definitionUri,
                displayName:
                  labware.displayName ?? labwareDef.metadata.displayName,
                labwareId: sequenceItem.labwareId,
              }
              const lid =
                sequenceItem.lidId != null
                  ? loadedLabware.find(lw => lw.id === sequenceItem.lidId)
                  : null
              if (sequenceItem.lidId != null && lid != null) {
                const lidDef = labwareDefinitions[lid.definitionUri]
                labwareStackItem.lidDisplayName = lidDef.metadata.displayName
                labwareStackItem.lidId = sequenceItem.lidId
              }
              sequenceAcc.push(labwareStackItem)
              return sequenceAcc
            } else if (sequenceItem.kind === 'onModule') {
              const module = loadedModules.find(
                lm =>
                  lm.id === sequenceItem.moduleId &&
                  getModuleType(lm.model) !== FLEX_STACKER_MODULE_TYPE &&
                  !(
                    getModuleType(lm.model) === VACUUM_MODULE_TYPE &&
                    addressableArea === VACUUM_MODULE_DOCK_A4_ADDRESSABLE_AREA
                  )
              )
              if (module == null) return sequenceAcc
              const moduleSlotName =
                module.location.slotName === SPAN7_8_10_11_SLOT
                  ? '7'
                  : module.location.slotName
              const moduleStackItem: ModuleInStack = {
                moduleId: sequenceItem.moduleId,
                moduleModel: module.model,
                moduleSlotName,
              }
              if (
                module.model === THERMOCYCLER_MODULE_V2 ||
                module.model === THERMOCYCLER_MODULE_V1
              ) {
                location =
                  module.location.slotName === '7'
                    ? TC_MODULE_LOCATION_OT2
                    : TC_MODULE_LOCATION_OT3
              }
              sequenceAcc.push(moduleStackItem)
            }
            return sequenceAcc
          },
          [topLabware]
        )
      } else if (
        command.commandType === 'loadLidStack' &&
        command.result?.definition != null &&
        command.result?.stackLocationSequence != null
      ) {
        const locationSequence = command.result.stackLocationSequence
        const cutoutId = locationSequence.find(
          (
            sequenceItem
          ): sequenceItem is OnCutoutFixtureLocationSequenceComponent =>
            sequenceItem.kind === 'onCutoutFixture'
        )?.cutoutId
        const addressableArea = locationSequence.find(
          (
            sequenceItem
          ): sequenceItem is OnAddressableAreaLocationSequenceComponent =>
            sequenceItem.kind === 'onAddressableArea'
        )?.addressableAreaName
        if (cutoutId == null && addressableArea == null) return acc
        location =
          addressableArea != null
            ? getSlotDisplayNameFromAAWithFakes(addressableArea)
            : getCutoutDisplayName(cutoutId as CutoutId)
        if (cutoutId == null || Object.keys(acc).includes(location)) {
          return acc
        }
        const lidsArray: LabwareInStack[] =
          command.result.labwareIds.toReversed().map(lidId => {
            return {
              labwareId: lidId,
              definitionUri: getLabwareDefURI(command.result?.definition!),
              displayName:
                command.result?.definition?.metadata.displayName ?? '',
            }
          }) ?? []
        stackFromCommand = command.result.stackLocationSequence.reduce<
          StackItem[]
        >((sequenceAcc, sequenceItem) => {
          if (sequenceItem.kind === 'onLabware') {
            const labware = loadedLabware.find(
              lw => lw.id === sequenceItem.labwareId
            )
            if (labware == null) return sequenceAcc
            const labwareDef = labwareDefinitions[labware.definitionUri]
            const labwareStackItem: LabwareInStack = {
              definitionUri: labware.definitionUri,
              displayName:
                labware.displayName ?? labwareDef.metadata.displayName,
              labwareId: sequenceItem.labwareId,
            }
            sequenceAcc.push(labwareStackItem)
          }
          return sequenceAcc
        }, lidsArray)
      }
      if (location === '') return acc
      const existingStacks = acc[location] ?? []
      if (
        existingStacks.some(existingStack =>
          getIsExtensionOfExistingStack(existingStack, stackFromCommand)
        )
      ) {
        return acc
      }
      return {
        ...acc,
        [location]: [...existingStacks, stackFromCommand],
      }
    }, {})

  const labwareAndLidOnDeck = rawStacks

  // add stacker labware after as we don't want the order of these commands reversed
  const allLabwareOnDeck = commands
    .filter(
      (
        command
      ): command is
        | FlexStackerSetStoredLabwareRunTimeCommand
        | FlexStackerFillRunTimeCommand =>
        ['flexStacker/setStoredLabware', 'flexStacker/fill'].includes(
          command.commandType
        )
    )
    .reduce<StackedItemsOnDeck>((acc, command) => {
      if (command.result == null) return acc
      const stackFromCommand: StackItem[] = []
      let location = ''
      const offDeckArray = [...(acc.offDeck?.[0] ?? [])]
      if (command.commandType === 'flexStacker/setStoredLabware') {
        const definitionUri = getLabwareDefURI(
          command.result.primaryLabwareDefinition
        )
        const displayName =
          command.result.primaryLabwareDefinition.metadata.displayName
        const lidDisplayName =
          command.result.lidLabwareDefinition != null
            ? command.result.lidLabwareDefinition.metadata.displayName
            : undefined
        const stackerModule = loadedModules.find(
          module => module.id === command.params.moduleId
        )
        if (stackerModule == null) return acc
        const hopperLocation = getStackerLocationFromSlotName(
          stackerModule.location.slotName
        )
        // after the first setStoredLabware, future labware will be treated as offdeck
        if (Object.keys(acc).includes(hopperLocation)) {
          command.result.storedLabware?.forEach(labwareGroup => {
            offDeckArray.push({
              definitionUri,
              displayName,
              labwareId: labwareGroup.primaryLabwareId,
              lidDisplayName,
              lidId: labwareGroup.lidLabwareId ?? undefined,
            })
          })
          return { ...acc, offDeck: [offDeckArray] }
        } else {
          // reverse the order of this array so we add the labware in top to bottom
          const labwareInHopper: StackItem[] =
            command.result.storedLabware?.toReversed().map(labwareGroup => {
              return {
                definitionUri,
                displayName,
                labwareId: labwareGroup.primaryLabwareId,
                lidDisplayName,
                lidId: labwareGroup.lidLabwareId ?? undefined,
              }
            }) ?? []
          labwareInHopper.push({
            moduleModel: stackerModule.model,
            moduleId: command.params.moduleId,
            moduleSlotName: stackerModule.location.slotName,
          })

          return { ...acc, [hopperLocation]: [labwareInHopper] }
        }
      } else if (command.commandType === 'flexStacker/fill') {
        location = 'offDeck'
        const definitionUri = command.result.primaryLabwareURI
        const displayName =
          labwareDefinitions[definitionUri].metadata.displayName
        const lidDefinitionUri = command.result.lidLabwareURI
        const lidDisplayName =
          lidDefinitionUri != null
            ? labwareDefinitions[lidDefinitionUri].metadata.displayName
            : undefined
        command.result.addedLabware?.forEach(labwareGroup => {
          offDeckArray.push({
            definitionUri,
            displayName,
            labwareId: labwareGroup.primaryLabwareId,
            lidDisplayName,
            lidId: labwareGroup.lidLabwareId ?? undefined,
          })
        })
        return { ...acc, offDeck: [offDeckArray] }
      }
      return { ...acc, [location]: [stackFromCommand] }
    }, labwareAndLidOnDeck)

  const labwareAndModulesOnDeck = loadedModules.reduce<StackedItemsOnDeck>(
    (acc, module) => {
      const moduleId = module.id
      if (
        Object.values(acc).some(stacks =>
          stacks
            .flat()
            .some(
              (stackItem): stackItem is ModuleInStack =>
                'moduleId' in stackItem && stackItem.moduleId === moduleId
            )
        )
      ) {
        return acc
      } else {
        const slotName =
          getModuleType(module.model) === FLEX_STACKER_MODULE_TYPE
            ? getStackerLocationFromSlotName(module.location.slotName)
            : module.location.slotName
        const moduleOnDeck = {
          moduleModel: module.model,
          moduleId,
          moduleSlotName: module.location.slotName,
        }
        return { ...acc, [slotName]: [[moduleOnDeck]] }
      }
    },
    allLabwareOnDeck
  )
  return labwareAndModulesOnDeck
}

export function getLabwareLiquidRenderInfoFromStack(
  labwareInStack: LabwareInStack[],
  labwareByLiquidId?: LabwareByLiquidId
): LabwareLiquidRenderInfo[] {
  return labwareInStack.reduce<LabwareLiquidRenderInfo[]>((acc, stackItem) => {
    const liquidInfo =
      labwareByLiquidId != null
        ? getLiquidsByIdForLabware(stackItem.labwareId, labwareByLiquidId)
        : {}
    const liquidCount = Object.keys(liquidInfo).length
    const matchingLabwareIndex = acc.findIndex(
      lw =>
        lw.definitionUri === stackItem.definitionUri &&
        (lw.lidDisplayName == null ||
          lw.lidDisplayName === stackItem.lidDisplayName)
    )
    if (
      matchingLabwareIndex !== -1 &&
      matchingLabwareIndex === acc.length - 1
    ) {
      acc[matchingLabwareIndex].quantity += 1
      acc[matchingLabwareIndex].liquids += liquidCount
    } else {
      acc.push({
        ...stackItem,
        quantity: 1,
        liquids: liquidCount,
      })
    }
    return acc
  }, [])
}

// filter function to get stacks with no modules and on deck
export function getLabwareOnDeck(itemsOnDeck: StackedItemsOnDeck): {
  [location: string]: LabwareInStack[]
} {
  const result: { [location: string]: LabwareInStack[] } = {}
  for (const [key, stacks] of Object.entries(itemsOnDeck)) {
    if (key === 'offDeck') continue
    const flatItems = stacks.flat()
    if (
      flatItems.every((item): item is LabwareInStack => 'labwareId' in item)
    ) {
      result[key] = flatItems
    }
  }
  return result
}

// filter function to get stacks that include labware
export function getStacksWithLabware(itemsOnDeck: StackedItemsOnDeck): {
  [location: string]: StackItem[]
} {
  const result: { [location: string]: StackItem[] } = {}
  for (const [key, stacks] of Object.entries(itemsOnDeck)) {
    const flatItems = stacks.flat()
    if (flatItems.some((item): item is LabwareInStack => 'labwareId' in item)) {
      result[key] = flatItems
    }
  }
  return result
}

function getLabwareFromCommand(
  command: LoadLabwareRunTimeCommand,
  loadLidCommands: LoadLidOnLabwareCommand[]
): LabwareInStack | null {
  if (command.result == null) return null
  const labware: LabwareInStack = {
    labwareId: command.result.labwareId,
    definitionUri: getLabwareDefURI(command.result.definition),
    displayName:
      command.params.displayName ??
      command.result.definition.metadata.displayName,
  }
  const lidCommand = loadLidCommands.find(
    lidCommand =>
      lidCommand.params.location.labwareId === command.result?.labwareId
  )
  labware.lidDisplayName =
    lidCommand?.result != null
      ? lidCommand.result.definition.metadata.displayName
      : undefined
  labware.lidId =
    lidCommand?.result != null ? lidCommand.result.labwareId : undefined
  return labware
}

// filter function to get off deck labware stacks
export function getOffDeckRenderInfo(
  stackedItems: StackedItemsOnDeck
): LabwareLiquidRenderInfo[] {
  const offDeckItems =
    stackedItems.offDeck != null
      ? (stackedItems.offDeck[0] ?? []).filter(
          (item): item is LabwareInStack => 'labwareId' in item
        )
      : null
  if (offDeckItems == null) {
    return []
  } else {
    return offDeckItems.reduce<LabwareLiquidRenderInfo[]>((acc, stackItem) => {
      const matchingLabwareIndex = acc.findIndex(
        lw =>
          lw.definitionUri === stackItem.definitionUri &&
          (lw.lidDisplayName == null ||
            lw.lidDisplayName === stackItem.lidDisplayName)
      )
      if (
        matchingLabwareIndex !== -1 &&
        matchingLabwareIndex === acc.length - 1
      ) {
        acc[matchingLabwareIndex].quantity += 1
      } else {
        acc.push({
          ...stackItem,
          quantity: 1,
          liquids: 0,
        })
      }
      return acc
    }, [])
  }
}

// filter function to get stacks that include modules
export function getStacksOnModules(itemsOnDeck: StackedItemsOnDeck): {
  [location: string]: {
    // This could be typed more cleverly as:
    // [ModuleInStack, ...StackItem[]]
    // if we're sure that the module is always the first element in the array,
    // but I'm not sure if that's actually the case.
    allItemsInStack: StackItem[]
    moduleInStack: ModuleInStack
  }
} {
  return Object.entries(itemsOnDeck).reduce((acc, entry) => {
    const [location, stacks] = entry
    const flatStack = stacks.flat()
    const moduleInStack = flatStack.find(
      (stackItem): stackItem is ModuleInStack => 'moduleId' in stackItem
    )
    return moduleInStack != null
      ? {
          ...acc,
          [location]: {
            allItemsInStack: flatStack,
            moduleInStack,
          },
        }
      : acc
  }, {})
}

export function getTopLabwareFromStack(
  itemsOnDeck: StackItem[]
): LabwareInStack | null {
  const topLabwareInStack = itemsOnDeck.find(
    (stackedItem): stackedItem is LabwareInStack => 'labwareId' in stackedItem
  )
  return topLabwareInStack ?? null
}

export function getModuleFromStack(
  itemsOnDeck: StackItem[]
): ModuleInStack | null {
  const moduleInStack = itemsOnDeck.find(
    (stackedItem): stackedItem is ModuleInStack => 'moduleId' in stackedItem
  )
  return moduleInStack ?? null
}

export const getSortedStartingDeckEntries = (
  startingDeck: StackedItemsOnDeck
): Array<{
  location: string
  stack: StackItem[]
}> => {
  const entriesOnDeck = Object.entries(startingDeck).filter(
    ([location]) => location !== 'offDeck'
  )
  const stacksWithLabware = entriesOnDeck.flatMap(([location, stacks]) => {
    const labwareStacks = stacks.filter(stack =>
      stack.some(item => 'labwareId' in item)
    )
    return labwareStacks.map(stack => ({ location, stack }))
  })
  const sortedStartingDeckEntries = stacksWithLabware.sort((a, b) =>
    a.location.localeCompare(b.location)
  )
  return sortedStartingDeckEntries
}
