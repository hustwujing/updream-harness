import {expect, test, vi} from 'vitest';
import {attachWJ} from './wj';

const session = {ingress:'frpc', authenticated:true, authentication_required:false};
function fixture() {
  const page = Object.assign(new EventTarget(), {location:new URL('https://example.test/demo/?thread=a#id')});
  const sdk = {installWJ:vi.fn(), closeWJ:vi.fn()};
  return {page, sdk, load:vi.fn().mockResolvedValue(sdk)};
}

test('only authenticated HTTPS ingress sessions load the same-origin SDK', async () => {
  const {page, sdk, load} = fixture();
  for (const state of [null,{...session,ingress:'direct'},{...session,authenticated:false},{...session,authentication_required:true}]) {
    attachWJ(state,page,load);
  }
  page.location.protocol='http:';
  attachWJ(session,page,load);
  expect(load).not.toHaveBeenCalled();
  page.location.protocol='https:';
  const dispose=attachWJ(session,page,load);
  await Promise.resolve();
  expect(load).toHaveBeenCalledWith('https://example.test/demo/_p2p/sdk.js');
  expect(sdk.installWJ).toHaveBeenCalledOnce();
  page.dispatchEvent(new Event('pagehide'));
  expect(sdk.closeWJ).toHaveBeenCalledOnce();
  dispose();
  page.dispatchEvent(new Event('pagehide'));
  expect(sdk.closeWJ).toHaveBeenCalledTimes(2);
});

test('a late or unavailable module does not enable the tunnel after navigation', async () => {
  const {page, sdk, load} = fixture();
  attachWJ(session,page,load)();
  const dispose=attachWJ(session,page,vi.fn().mockRejectedValue(new Error('offline')));
  await Promise.resolve();
  dispose();
  expect(sdk.installWJ).not.toHaveBeenCalled();
});
