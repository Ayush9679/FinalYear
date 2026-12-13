const { withAndroidManifest, withInfoPlist } = require('@expo/config-plugins');

module.exports = function withLocalHttp(config) {
  const api = process.env.EXPO_PUBLIC_API_BASE_URL || '';
  const privateIpv4 = /^(10\.|127\.|169\.254\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.)/.test(new URL(api).hostname);
  const allowPrivateDemo = process.env.MOBILE_PRIVATE_HTTP === '1' && api.startsWith('http://') && privateIpv4;
  if (process.env.MOBILE_DEV_HTTP !== '1' && !allowPrivateDemo) return config;
  config = withAndroidManifest(config, mod => {
    const app = mod.modResults.manifest.application?.[0];
    if (app) app.$['android:usesCleartextTraffic'] = 'true';
    return mod;
  });
  return withInfoPlist(config, mod => {
    mod.modResults.NSAppTransportSecurity = { NSAllowsArbitraryLoads: true };
    return mod;
  });
};
