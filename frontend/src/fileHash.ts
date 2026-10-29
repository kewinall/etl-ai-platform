export function hashFile(file: File, progress: (bytes: number) => void, signal: AbortSignal): Promise<string> {
  return new Promise((resolve, reject) => {
    const worker = new Worker(new URL('./fileHash.worker.ts', import.meta.url), { type: 'module' })
    const clean = () => { worker.terminate(); signal.removeEventListener('abort', abort) }
    const abort = () => { clean(); reject(new Error('已停止讀取檔案。')) }
    signal.addEventListener('abort', abort, { once: true })
    if (signal.aborted) { abort(); return }
    worker.onmessage = event => {
      if (event.data.error) { clean(); reject(new Error(event.data.error)) }
      else if (event.data.digest) { clean(); resolve(event.data.digest) }
      else progress(event.data.progress)
    }
    worker.onerror = () => { clean(); reject(new Error('檔案檢查程序無法執行，請重新選擇檔案。')) }
    worker.postMessage(file)
  })
}
