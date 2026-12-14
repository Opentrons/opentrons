import { HashRouter, Route, Routes } from 'react-router-dom'
// labware library entry
import { createRoot, hydrateRoot } from 'react-dom/client'

import './styles.global.module.css'

import '@opentrons/components/styles/global'

import { App } from './components/App'
import { LabwareCreator } from './labware-creator'

export * from './labware-creator'

const $root = document.getElementById('root')

if (!$root) {
  throw new Error('fatal: :root not found')
}

const Root = (): JSX.Element => (
  <HashRouter>
    <Routes>
      <Route path={'/create'} element={<LabwareCreator />} />
      <Route path={'*'} element={<App />} />
    </Routes>
  </HashRouter>
)

if ($root.hasChildNodes()) {
  hydrateRoot($root, <Root />)
} else {
  createRoot($root).render(<Root />)
}
