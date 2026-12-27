export const REPO = 'https://github.com/Srijond/Dekhao_AI'
export const RELEASE = `${REPO}/releases/latest`
export const INSTALLER = `${RELEASE}/download/DekhaoSetup.exe` // the newest release's installer
const BASE = import.meta.env.BASE_URL

export const asset = (path: string) => `${BASE}${path}`
