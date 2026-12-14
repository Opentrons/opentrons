// labware library entry
import { HashRouter, Route, Routes } from 'react-router-dom'
import { createRoot, hydrateRoot } from 'react-dom/client'
import { App } from './components/App'
import { LabwareCreator } from './labware-creator'

import '@opentrons/components/styles/global'
import './styles.global.module.css'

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

