import { QueryClient, QueryClientProvider } from 'react-query'
import { Provider } from 'react-redux'
import { MemoryRouter } from 'react-router-dom'
import { legacy_createStore } from 'redux'

import { VIEWPORT } from '@opentrons/components'

import { configReducer } from '/app/redux/config/reducer'

import { AnalysisFailedModal } from './AnalysisFailedModal'

import type { Meta, Story } from '@storybook/react-vite'

const queryClient = new QueryClient()

export default {
  title: 'ODD/Organisms/AnalysisFailedModal',
  component: AnalysisFailedModal,
  ...VIEWPORT.touchScreenViewport,
  decorators: [
    Story => (
      <QueryClientProvider client={queryClient}>
        <Provider store={store}>
          <MemoryRouter>
            <Story />
          </MemoryRouter>
        </Provider>
      </QueryClientProvider>
    ),
  ],
} as Meta

const dummyConfig = {
  config: {
    isOnDevice: true,
  },
  discovery: {
    robotsByName: {},
  },
} as any

const store: Store<any> = legacy_createStore(
  configReducer,
  dummyConfig as StoreEnhancer
)

const Template: Story<
  React.ComponentProps<typeof AnalysisFailedModal>
> = args => <AnalysisFailedModal {...args} />

export const AnalysisFailed = Template.bind({})
AnalysisFailed.args = {
  errors: [
    'analysis failed reason message 1',
    'analysis failed reason message 2',
  ],
  protocolId: 'mockProtocolId',
  setShowAnalysisFailedModal: () => {},
}
