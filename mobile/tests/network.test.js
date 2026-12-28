const { mkdir, mkdtemp, readFile, readdir, rm, writeFile } = require('node:fs/promises');
const { tmpdir } = require('node:os');
const path = require('node:path');
const { XML } = require('expo/config-plugins');
const withLocalNetwork = require('../plugins/local-network');

test('prebuilding twice confines HTTP to exact emulator hosts in debug variants', async () => {
  const root = await mkdtemp(path.join(tmpdir(), 'demo-android-'));
  const src = path.join(root, 'app', 'src');
  const manifest = (variant) => path.join(src, variant, 'AndroidManifest.xml');
  const main = '<manifest><application /></manifest>';
  const debug = '<manifest xmlns:android="http://schemas.android.com/apk/res/android"><application android:usesCleartextTraffic="true" /></manifest>';
  try {
    for (const variant of ['main', 'debug', 'debugOptimized']) {
      await mkdir(path.join(src, variant), { recursive: true });
      await writeFile(manifest(variant), variant === 'main' ? main : debug);
    }
    const { dangerous } = withLocalNetwork({}).mods.android;
    for (let pass = 0; pass < 2; pass++) {
      await dangerous({ modRequest: { platform: 'android', platformProjectRoot: root } });
    }

    expect(await readFile(manifest('main'), 'utf8')).toBe(main);
    expect(await readdir(path.join(src, 'main'))).toEqual(['AndroidManifest.xml']);
    for (const variant of ['debug', 'debugOptimized']) {
      const xml = await XML.readXMLAsync({ path: manifest(variant) });
      expect(xml.manifest.application[0].$).toMatchObject({
        'android:usesCleartextTraffic': 'false',
        'android:networkSecurityConfig': '@xml/local_network',
      });
      const policy = await XML.readXMLAsync({ path: path.join(src, variant, 'res/xml/local_network.xml') });
      expect(policy['network-security-config']).toEqual({
        'base-config': [{ $: { cleartextTrafficPermitted: 'false' } }],
        'domain-config': [{
          $: { cleartextTrafficPermitted: 'true' },
          domain: ['127.0.0.1', 'localhost', '10.0.2.2'],
        }],
      });
    }
  } finally {
    await rm(root, { recursive: true, force: true });
  }
});
