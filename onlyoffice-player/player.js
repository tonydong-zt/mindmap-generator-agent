(function () {
  const plugin = window.Asc.plugin
  const channel = 'mindmap-ppt-player'
  let hostOrigin = ''
  let targetPage = 1
  let starting = false
  let playing = false

  function report(type, page) {
    window.top.postMessage({ channel, type, page }, hostOrigin)
  }

  plugin.init = function () {
    plugin.attachEditorEvent('onSlideShowBegin', function () {
      playing = true
      plugin.executeMethod('GoToSlideInSlideShow', [targetPage])
    })

    plugin.attachEditorEvent('onSlideShowSlideChanged', function (event) {
      if (!Number.isInteger(event?.slideIndex)) return
      const current = event.slideIndex + 1
      if (starting && current !== targetPage) return
      starting = false
      report('page', current)
    })

    plugin.attachEditorEvent('onSlideShowEnd', function () {
      playing = false
      if (hostOrigin) report('end')
    })

    window.addEventListener('message', function (event) {
      const command = event.data
      if (event.source !== window.top || event.origin === 'null' || command?.channel !== channel || command.type !== 'goto' ||
          !Number.isInteger(command.page) || command.page < 1) return
      const origin = new URL(event.origin)
      const trustedHost = origin.origin === window.location.origin ||
        ['localhost', '127.0.0.1', '[::1]'].includes(origin.hostname)
      if (!['http:', 'https:'].includes(origin.protocol) ||
          !trustedHost ||
          (hostOrigin && hostOrigin !== event.origin)) return
      hostOrigin = event.origin
      targetPage = command.page
      if (playing) {
        plugin.executeMethod('GoToSlideInSlideShow', [targetPage])
      } else if (!starting) {
        starting = true
        plugin.executeMethod('GoToSlide', [targetPage], function () {
          plugin.executeMethod('StartSlideShow')
        })
      }
    })

    window.top.postMessage({ channel, type: 'ready' }, '*')
  }

  plugin.button = function () {}
})()
