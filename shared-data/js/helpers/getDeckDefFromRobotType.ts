import standardOt2DeckDef from '../../deck/definitions/5/ot2_standard.json'
import standardFlexDeckDef from '../../deck/definitions/5/ot3_standard.json'

import type { DeckDefinition, RobotType } from '../types'

export const getDeckDefFromRobotType = (
  robotType: RobotType
): DeckDefinition => {
  // @ts-expect-error imported JSON not playing nice with TS. see https://github.com/microsoft/TypeScript/issues/32063
  return robotType === 'OT-3 Standard'
    ? standardFlexDeckDef
    : standardOt2DeckDef
}
