import { useEffect, useState } from 'react'
import mathjaxScript from 'mathjax/es5/tex-svg.js?url'

type Engine = {
  startup: { promise: Promise<void> }
  tex2svgPromise: (latex: string, options: { display: boolean }) => Promise<HTMLElement>
}

let engine: Promise<Engine> | undefined
let lastRender: Promise<void> = Promise.resolve()

function mathJax(): Promise<Engine> {
  if (!engine) {
    engine = new Promise((resolve, reject) => {
      const host = window as unknown as { MathJax: Engine | Record<string, unknown> }
      host.MathJax = {
        startup: { typeset: false },
        tex: { packages: ['base', 'ams', 'newcommand'], maxBuffer: 1500, maxMacros: 200 },
        svg: { fontCache: 'none' },
        options: { enableMenu: false },
      }
      const script = document.createElement('script')
      script.src = mathjaxScript
      script.onload = () => {
        const service = host.MathJax as Engine
        if (!service.startup?.promise) {
          reject(new Error('公式渲染组件启动失败'))
          return
        }
        service.startup.promise.then(() => resolve(service), reject)
      }
      script.onerror = reject
      document.head.append(script)
    })
  }
  return engine
}

export async function mathSvg(latex: string): Promise<SVGSVGElement> {
  const render = lastRender.then(async () => {
    const service = await mathJax()
    const container = await service.tex2svgPromise(latex, { display: false })
    const svg = container.querySelector('svg')
    if (!svg || svg.querySelector('[data-mml-node="merror"]')) throw new Error('无法渲染这一条 LaTeX 公式')
    return svg
  })
  lastRender = render.then(() => undefined, () => undefined)
  return render
}

export function Formula({ latex }: { latex: string }) {
  const [markup, setMarkup] = useState('')
  useEffect(() => {
    let live = true
    setMarkup('')
    if (latex) void mathSvg(latex).then(svg => { if (live) setMarkup(svg.outerHTML) }).catch(() => {})
    return () => { live = false }
  }, [latex])
  if (!latex) return null
  return markup ? <div className="formula" role="math" aria-label={latex} dangerouslySetInnerHTML={{ __html: markup }} /> :
    <code className="formula">{latex}</code>
}

