<?php
// Fill the pod's volumes from the image. The chart runs this with `php -r`,
// because the image has no shell.
//
// public/ and bootstrap/cache/ are copied over whatever is there. storage/ is
// seeded: missing directories and files are added, existing files are kept.

set_error_handler(function (int $level, string $message): never {
    fwrite(STDERR, "copy-assets: {$message}\n");
    exit(1);
});

function copyTree(string $from, string $to, bool $overwrite): void
{
    $items = new RecursiveIteratorIterator(
        new RecursiveDirectoryIterator($from, FilesystemIterator::SKIP_DOTS),
        RecursiveIteratorIterator::SELF_FIRST
    );
    $copied = 0;
    foreach ($items as $item) {
        $target = $to . '/' . $items->getSubPathname();
        if ($item->isDir()) {
            is_dir($target) || mkdir($target, 0755, true);
        } elseif ($overwrite || !file_exists($target)) {
            copy($item->getPathname(), $target);
            $copied++;
        }
    }
    fwrite(STDOUT, "{$from} -> {$to}: {$copied} files copied\n");
}

$app = '/var/www/bookstack';
copyTree("{$app}/public", '/public', true);
copyTree("{$app}/bootstrap/cache", '/bootstrap-cache', true);
copyTree("{$app}/storage", '/storage', false);
