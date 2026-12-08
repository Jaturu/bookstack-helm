<?php
// Contract checks that run inside the image, which has no shell. Started by
// tests/image-test.sh as the image's own user with a read-only root filesystem.

$failed = 0;
function check(string $name, bool $ok, string $detail = ''): void {
    global $failed;
    echo ($ok ? 'PASS ' : 'FAIL ') . $name . ($ok || $detail === '' ? '' : "  [$detail]") . PHP_EOL;
    if (!$ok) { $failed = 1; }
}
function run(array $command): array {
    $p = proc_open($command, [1 => ['pipe', 'w'], 2 => ['redirect', 1]], $pipes);
    $out = stream_get_contents($pipes[1]);
    return [proc_close($p), $out];
}
// The paths for which $bad returns true, which should be none.
function none(array $paths, callable $bad): array {
    $hits = implode(' ', array_filter($paths, $bad));
    return [$hits === '', $hits];
}

$fpm = ['php-fpm', '--fpm-config', '/etc/bookstack/php-fpm.conf'];
$me = stat('/proc/self');
check('runs as uid/gid 33', $me['uid'] === 33 && $me['gid'] === 33, "{$me['uid']}:{$me['gid']}");

$want = getenv('EXPECT_VERSION');
$have = trim((string) file_get_contents('version'));
check("contains BookStack $want", $have === $want, $have);

$extensions = ['ctype', 'curl', 'dom', 'fileinfo', 'gd', 'iconv', 'mbstring', 'mysqlnd', 'openssl', 'pdo',
    'pdo_mysql', 'session', 'simplexml', 'tokenizer', 'xml', 'xmlreader', 'xmlwriter', 'zip', 'Zend OPcache'];
check('has the PHP extensions BookStack requires', ...none($extensions, fn ($e) => !extension_loaded($e)));
$gd = gd_info();
check('gd handles JPEG, PNG, GIF, WebP and AVIF', ...none(
    ['JPEG Support', 'PNG Support', 'GIF Create Support', 'WebP Support', 'AVIF Support'], fn ($f) => empty($gd[$f])));

[$code, $out] = run([...$fpm, '-tt']);
check('php-fpm config is valid', $code === 0, $out);
check('php-fpm listens on loopback only, with the ping endpoint',
    str_contains($out, 'listen = 127.0.0.1:9000') && str_contains($out, 'ping.path = /fpm-ping'));

[, $out] = run(['php', 'artisan', '--version']);
check('Laravel boots (php artisan)', str_contains($out, 'Laravel Framework'), $out);

// image-test.sh mounts an ini file that sets 77M.
[, $out] = run(['php-fpm', '-i']);
check('ini files in /etc/bookstack/php.d override the image (cli + fpm)',
    ini_get('upload_max_filesize') === '77M' && str_contains($out, 'upload_max_filesize => 77M'));

check('writable paths are owned by uid/gid 33', ...none(['storage', 'bootstrap/cache', 'public/uploads'],
    fn ($d) => fileowner($d) !== 33 || filegroup($d) !== 33));
check('application code is root-owned and not writable', ...none(['artisan', 'app', 'vendor', 'public/index.php'],
    fn ($p) => fileowner($p) !== 0 || (fileperms($p) & 0022) !== 0));
check('storage/ skeleton exists for the chart to seed onto its volume', ...none(
    ['storage/framework/cache', 'storage/framework/sessions', 'storage/framework/views', 'storage/logs', 'storage/uploads'],
    fn ($d) => !is_dir($d)));
check('compiled assets present', is_file('public/dist/app.js'));
check('build-only paths removed', ...none(
    ['tests', 'dev', 'resources/js', 'resources/sass', 'package.json', 'phpunit.xml', '.git'], 'file_exists'));
$aws = 'vendor/aws/aws-sdk-php/src';
check('AWS SDK trimmed to the S3 client', is_dir("$aws/S3") && !is_dir("$aws/Ec2") && !is_dir("$aws/DynamoDb"));

$tools = fn (array $names) => array_merge(...array_map(fn ($n) => ["/usr/bin/$n", "/bin/$n", "/sbin/$n"], $names));
check('no build tools', ...none($tools(['git', 'composer', 'gcc', 'cc', 'make']), 'file_exists'));
if (getenv('VARIANT') === 'dev') {
    check('-dev has a shell and apk', is_executable('/bin/sh') && is_executable('/usr/bin/apk'));
} else {
    check('no shell and no package manager', ...none($tools(['sh', 'ash', 'bash', 'busybox', 'apk']), 'file_exists'));
}

exit($failed);
