import React from 'react'
import { createRoot } from 'react-dom/client'

const root = document.getElementById('root')
if (!root) throw new Error('Missing root element')

createRoot(root).render(
  <React.StrictMode>
    <main>
      <h1>ETL AI Platform</h1>
      <p>P1 平台基礎建置中。登入與業務功能尚未就緒。</p>
    </main>
  </React.StrictMode>,
)
