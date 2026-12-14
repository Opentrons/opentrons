import {
  FLEX_STACKER_MODULE_TYPE,
  VACUUM_MODULE_DOCK_A4_ADDRESSABLE_AREA,
  VACUUM_MODULE_TYPE,
} from '../constants'
import { getModuleType } from '../modules'
import { getLabwareDefinitionsByURIForProtocol } from './getLabwareDefinitionsByURIForProtocol'
import { getLabwareDefURI } from './getLabwareDefURI'
import { getLiquidsByIdForLabware } from './getLiquidsByIdForLabware'
import { getLocationsFrozenByCommand } from './getLocationsFrozenByCommand'
import {
  getLocationFromModule,
  getLocationNameFromLocationSequence,
  getLocationPartsFromSequence,
} from './startingDeckLocationNames'
import { locationIsOnLabware } from './symbolicPositionHelpers'

import type {
  LoadLabwareRunTimeCommand,
  LoadLidParams,
  LoadLidRunTimeCommand,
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

interface InProgressStackedItemsOnDeck {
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

// Get ID of StackItem of arbitrary type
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

// Display name for a labware definition. If the definition isn't known, fall back to the load name,
// which is the middle segment of a definition URI of the form `namespace/loadName/version`
const getDisplayNameFromDefinitionUri = (
  definitionUri: string,
  labwareDefinitions: LabwareDefinitionsByURI
): string =>
  labwareDefinitions[definitionUri]?.metadata.displayName ??
  definitionUri.split('/')[1] ??
  definitionUri

// Given a location sequence, returns the stack of labware and modules at that location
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
      const labwareStackItem: LabwareInStack = {
        definitionUri: labware.definitionUri,
        displayName:
          labware.displayName ??
          getDisplayNameFromDefinitionUri(
            labware.definitionUri,
            labwareDefinitions
          ),
        labwareId: sequenceItem.labwareId,
      }
      const lid =
        sequenceItem.lidId != null
          ? loadedLabware.find(lw => lw.id === sequenceItem.lidId)
          : null
      if (sequenceItem.lidId != null && lid != null) {
        labwareStackItem.lidDisplayName = getDisplayNameFromDefinitionUri(
          lid.definitionUri,
          labwareDefinitions
        )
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

// Returns the labware in newStack that is not already in existingStack (compared by id).
// Modules are never returned: they are fixtures that always stay on deck at their own location,
// so they must not be sent off deck along with the labware loaded on them.
function getNewLabwareFromStacks(
  existingStack: StackItem[],
  newStack: StackItem[]
): LabwareInStack[] {
  return newStack.filter(
    (newItem): newItem is LabwareInStack =>
      'labwareId' in newItem &&
      !existingStack.some(
        existingItem => getStackItemId(existingItem) === getStackItemId(newItem)
      )
  )
}

// Helper function, adds items in stack off deck
function addStackOffDeck(
  acc: InProgressStackedItemsOnDeck,
  newItems: StackItem[]
): InProgressStackedItemsOnDeck {
  return {
    ...acc,
    offDeck: {
      stack: [...(acc.offDeck?.stack ?? []), ...newItems],
      frozen: false,
    },
  }
}

// Logic for placing stacks at locations.
// Locations are 'frozen' by 'destructive' commands, see getLocationsFrozenByCommand for more info.
// Detects the state of a location at this point in the protocol and determines where to add the stack.
// setFrozen is for stacker commands that can only be called once.
// This is to handle cases where loadLabware() is called late into a protocol run.
// By detecting and handling destructive commands, we can narrow in on exactly what should be at the deck at start.
function placeStackAtLocation(
  acc: InProgressStackedItemsOnDeck,
  location: string,
  stack: StackItem[],
  labwareDefinitions: LabwareDefinitionsByURI,
  setFrozen: boolean = false
): InProgressStackedItemsOnDeck {
  // if location is empty and not frozen, add the stack there
  if (acc[location] == null) {
    return { ...acc, [location]: { stack, frozen: setFrozen } }
  }
  const { stack: existingStack, frozen: locationFrozen } = acc[location]
  // If the location is frozen, this must be a late load command. add this stack off deck instead
  if (locationFrozen) {
    return addStackOffDeck(acc, getNewLabwareFromStacks(existingStack, stack))
  }

  // unlikely but for completeness. unfrozen & empty stack but defined in the object for some reason.
  if (existingStack == null || existingStack.length === 0) {
    return { ...acc, [location]: { stack, frozen: setFrozen } }
  }
  // not frozen, and has existing non-empty stack
  // check if stacks are compatible,
  // e.g. existingStack = module + adapter, stack = module + adapter + labware
  if (getIsExtensionOfExistingStack(stack, existingStack)) {
    return { ...acc, [location]: { stack, frozen: setFrozen } }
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
      [location]: { stack: vacuumMerge, frozen: setFrozen },
    }
  }
  // here, something strange has happened.
  // A stack exists already at this location, but a load command has created an incompatible stack at the same location
  // the location isnt frozen (which could indicate a valid move and late load combination)
  // the protocol is likely invalid or doing something extremely strange.
  // In this case, we keep the existing stack at the location, add the new stack offdeck, and freeze the location
  // If we didn't freeze it, later loads could create inconsistent deck states.
  return addStackOffDeck(
    { ...acc, [location]: { stack: existingStack, frozen: true } },
    getNewLabwareFromStacks(existingStack, stack)
  )
}

/**
 * This function parses all commands in protocol order and makes a map of
 * shape [location]: ordered list of stacked items in slot at the start of a protocol, returning
 * exactly one array per utilized slot in the starting deck state
 * with an additional list for all off deck items.
 *
 * Works by traversing the list of commands in order.
 * loadLabware called early in a protocol places labware at the intended location.
 * loadLabware called late in a protocol triggers logic to track if the labware can be placed on deck safely at protocol setup,
 * and gets placed off deck otherwise.
 *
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

  const stacks = commands.reduce<InProgressStackedItemsOnDeck>(
    (
      acc: InProgressStackedItemsOnDeck,
      command: RunTimeCommand
    ): InProgressStackedItemsOnDeck => {
      if (command.commandType === 'loadLabware') {
        const commandLocation = command.params.location
        if (commandLocation === 'systemLocation') {
          return acc
        }
        // if labware is off deck, add its items off deck
        if (commandLocation === 'offDeck' && command.result != null) {
          const labware = getLabwareFromCommand(command, loadLidCommands)
          if (!labware) return acc
          return addStackOffDeck(acc, [labware])
        }
        // if command has a location sequence, find the correct location and add labware there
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
      // Lid stacks work pretty much the same as labware, just with some extra handling
      if (command.commandType === 'loadLidStack') {
        if (command.params.location === 'systemLocation') {
          return acc
        }
        // if lids are off deck, add them off deck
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
          return addStackOffDeck(acc, newLids)
        }
        // if locationsequence is present, find location and add stack there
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
            .map((lidId: string) => {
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
      // For the stacker, find the correct hopper and add labware there
      if (command.commandType === 'flexStacker/setStoredLabware') {
        if (command.result == null) return acc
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
        const hopperLocation = getLocationFromModule(stackerModule)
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
        // setting the stacker labware should freeze the hopper location, as you can only really do this once.
        return placeStackAtLocation(
          acc,
          hopperLocation,
          labwareInHopper,
          labwareDefinitions,
          true
        )
      }
      // for stacker fills, we add the labware off deck
      if (command.commandType === 'flexStacker/fill') {
        if (command.result == null) return acc
        const definitionUri = command.result.primaryLabwareURI
        // fill results only carry URIs, so the definitions may not be known
        const displayName = getDisplayNameFromDefinitionUri(
          definitionUri,
          labwareDefinitions
        )
        const lidDefinitionUri = command.result.lidLabwareURI
        const lidDisplayName =
          lidDefinitionUri != null
            ? getDisplayNameFromDefinitionUri(
                lidDefinitionUri,
                labwareDefinitions
              )
            : undefined
        const newLabware: StackItem[] = []
        command.result.addedLabware?.forEach(labwareGroup => {
          newLabware.push({
            definitionUri,
            displayName,
            labwareId: labwareGroup.primaryLabwareId,
            lidDisplayName,
            lidId: labwareGroup.lidLabwareId ?? undefined,
          })
        })
        return addStackOffDeck(acc, newLabware)
      }

      // if command is destructive, freeze all locations it affects.
      // 'destructive' here means that any further loadLabware would cause the protocol to be in an unclear state.
      // e.g. labware moves to/from a location
      const locationsFrozen = getLocationsFrozenByCommand(
        command,
        loadedModules,
        acc
      )
      return locationsFrozen.reduce<InProgressStackedItemsOnDeck>(
        (
          newAcc: InProgressStackedItemsOnDeck,
          location: string
        ): InProgressStackedItemsOnDeck => {
          return {
            ...newAcc,
            [location]: { stack: newAcc[location]?.stack ?? [], frozen: true },
          }
        },
        acc
      )
    },
    {}
  )

  // After going through all labware loads, this adds any missing modules to the deck
  const labwareAndModulesOnDeck =
    loadedModules.reduce<InProgressStackedItemsOnDeck>((acc, module) => {
      const moduleId = module.id
      if (
        Object.values(acc).some(({ stack }) =>
          stack?.some(
            (stackItem): stackItem is ModuleInStack =>
              'moduleId' in stackItem && stackItem.moduleId === moduleId
          )
        )
      ) {
        return acc
      } else {
        const slotName = getLocationFromModule(module)
        const moduleOnDeck = {
          moduleModel: module.model,
          moduleId,
          moduleSlotName: module.location.slotName,
        }
        return { ...acc, [slotName]: { stack: [moduleOnDeck], frozen: false } }
      }
    }, stacks)

  const finalStacks: StackedItemsOnDeck = {}
  Object.entries(labwareAndModulesOnDeck).forEach(([location, { stack }]) => {
    if (stack.length > 0) finalStacks[location] = [stack]
  })
  return finalStacks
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

// helper function to build labware object from a command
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
