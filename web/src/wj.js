// The optional SDK is served beside this application by the HTTPS ingress.
export function attachWJ(session, page = window, load = url => import(/* @vite-ignore */ url)) {
  if (session?.ingress !== 'frpc' || !session.authenticated || session.authentication_required ||
      page.location.protocol !== 'https:') return;

  const url = new URL('_p2p/sdk.js', page.location.href);
  let sdk, disposed = false;
  const close = () => sdk?.closeWJ?.();
  page.addEventListener('pagehide', close);
  load(url.href).then(module => {
    if (disposed) return;
    sdk = module;
    return sdk.installWJ();
  }).catch(() => {
    // The existing HTTP and object storage paths remain available without WJ.
    close();
  });
  return () => {
    disposed = true;
    page.removeEventListener('pagehide', close);
    close();
  };
}
