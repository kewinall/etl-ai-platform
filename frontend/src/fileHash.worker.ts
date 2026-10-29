import { sha256 } from '@noble/hashes/sha2.js'

self.onmessage = async (event: MessageEvent<File>) => {
  try {
    const file = event.data
    const hash = sha256.create()
    for (let offset = 0; offset < file.size; offset += 1024 * 1024) {
      const chunk = new Uint8Array(await file.slice(offset, offset + 1024 * 1024).arrayBuffer())
      hash.update(chunk)
      self.postMessage({ progress: Math.min(file.size, offset + chunk.length) })
    }
    self.postMessage({ digest: Array.from(hash.digest(), n => n.toString(16).padStart(2, '0')).join('') })
  } catch { self.postMessage({ error: '無法讀取檔案，請重新選擇。' }) }
}
