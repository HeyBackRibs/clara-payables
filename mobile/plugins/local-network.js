const { mkdir, readdir, writeFile } = require('node:fs/promises');
const path = require('node:path');
const { withDangerousMod, XML } = require('expo/config-plugins');

const policy = `<network-security-config>
  <base-config cleartextTrafficPermitted="false" />
  <domain-config cleartextTrafficPermitted="true">
    <domain>127.0.0.1</domain>
    <domain>localhost</domain>
    <domain>10.0.2.2</domain>
  </domain-config>
</network-security-config>
`;

module.exports = function withLocalNetwork(config) {
  return withDangerousMod(config, ['android', async (mod) => {
    const src = path.join(mod.modRequest.platformProjectRoot, 'app', 'src');
    const variants = ['debug'];
    if ((await readdir(src)).includes('debugOptimized')) variants.push('debugOptimized');

    for (const variant of variants) {
      const manifest = path.join(src, variant, 'AndroidManifest.xml');
      const xml = await XML.readXMLAsync({ path: manifest });
      const application = xml.manifest.application[0].$;
      // Replace the template's blanket cleartext opt-in; Android 7+ uses the policy instead.
      application['android:usesCleartextTraffic'] = 'false';
      application['android:networkSecurityConfig'] = '@xml/local_network';
      const resources = path.join(src, variant, 'res', 'xml');
      await mkdir(resources, { recursive: true });
      await writeFile(path.join(resources, 'local_network.xml'), policy);
      await XML.writeXMLAsync({ path: manifest, xml });
    }
    return mod;
  }]);
};
