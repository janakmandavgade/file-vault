import { compose } from './docker';

/** Remove the e2e stack and its volumes. Set E2E_KEEP_STACK=1 to inspect it afterwards. */
export default async function globalTeardown() {
  if (process.env.E2E_SKIP_DOCKER || process.env.E2E_KEEP_STACK) return;
  compose('down -v --remove-orphans');
}
