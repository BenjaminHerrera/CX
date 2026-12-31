// Loaded into every process of the queue test. The clock and all pauses run eight times as fast, or as QUEUE_TEST_SPEED says, the watcher reaches the
// simulated GitHub, and the load of the computer does not count. Limits for commands keep their real length.
const os = require('node:os'), http = require('node:http');
os.loadavg = () => [0, 0, 0];
const SPEED = Number(process.env.QUEUE_TEST_SPEED) || 8, RealDate = Date, epoch = Number(process.env.QUEUE_TEST_EPOCH);
const now = () => Math.round(epoch + (RealDate.now() - epoch) * SPEED);
globalThis.Date = class extends RealDate {
  constructor(...given) { if (given.length) super(...given); else super(now()); }
  static now() { return now(); }
};
for (const name of ['setTimeout', 'setInterval']) {
  const real = globalThis[name];
  // 61 seconds is what one worker gets that never ends.
  globalThis[name] = Object.assign((run, ms, ...rest) => real(run, ms >= 400 && ms <= 10000 ? ms / SPEED : ms === 61000 ? 6000 : ms, ...rest), real);
}
const fetchReal = globalThis.fetch;
globalThis.fetch = async (url, options = {}) => {
  const {host, pathname, search} = new URL(url);
  if (host !== 'api.github.com') return fetchReal(url, options);
  return new Promise((resolve, reject) => {
    const request = http.request({socketPath:process.env.QUEUE_TEST_DIR + '/gh.sock', method:options.method || 'GET', path:pathname + search, signal:options.signal}, response => {
      const parts = [];
      response.on('data', part => parts.push(part));
      response.on('end', () => resolve(new Response([204,304].includes(response.statusCode) ? null : Buffer.concat(parts),
        {status:response.statusCode, headers:Object.fromEntries(Object.entries(response.headers).map(([key, value]) => [key, String(value)]))})));
    });
    request.on('error', reject);
    request.end();
  });
};
if (/cx-watch$/.test(process.argv[1] || '') && process.argv[2] === 'github') process.argv.push('--interval', '10');
