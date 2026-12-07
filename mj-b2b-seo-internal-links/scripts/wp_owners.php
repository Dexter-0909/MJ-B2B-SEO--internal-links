<?php
/** Read-only inventory of public WordPress objects, templates and registered field shapes.
 * Run inside the intended installation with wp eval-file. Emits JSON; never posts content.
 */
if (!defined('ABSPATH') || !defined('WP_CLI') || !WP_CLI) {
    return;
}

$home = home_url('/');
$front = (int) get_option('page_on_front');
$posts_page = (int) get_option('page_for_posts');
$objects = [];
$groups = [];
$warnings = [];
$shape = static function (array $fields, string $prefix = '') use (&$shape): array {
    $result = [];
    foreach ($fields as $f) {
        $name = (string) ($f['name'] ?? '');
        $type = (string) ($f['type'] ?? '');
        if ($name === '' || in_array($type, ['tab', 'message', 'accordion'], true)) continue;
        $path = $prefix . $name;
        $result[] = ['path' => $path, 'type' => $type, 'label' => (string) ($f['label'] ?? '')];
        if (!empty($f['sub_fields']) && is_array($f['sub_fields'])) {
            $child_prefix = $type === 'clone' && empty($f['prefix_name']) ? $prefix : $path . '.';
            $result = array_merge($result, $shape($f['sub_fields'], $child_prefix));
        }
    }
    return $result;
};

foreach (get_post_types(['public' => true], 'objects') as $type => $definition) {
    if ($type === 'attachment' || !is_post_type_viewable($definition)) continue;
    $page = 1;
    do {
        $records = get_posts(['post_type' => $type, 'post_status' => 'publish', 'has_password' => false,
            'posts_per_page' => 200, 'paged' => $page++, 'orderby' => 'ID', 'order' => 'ASC',
            'suppress_filters' => false]);
        foreach ($records as $post) {
            $id = (int) $post->ID;
            $link = get_permalink($post);
            if (!$link) continue;
            $template = get_page_template_slug($post) ?: 'default';
            $role = $id === $front ? 'front-page' : ($id === $posts_page ? 'posts-index' : 'singular');
            $candidates = $role === 'front-page' ? ['front-page.php'] : [];
            if ($role === 'posts-index') {
                $candidates = ['home.php', 'index.php'];
            } else {
                if ($template !== 'default' && validate_file($template) === 0) $candidates[] = $template;
                $fallback = $type === 'page'
                    ? ['page-' . $post->post_name . '.php', 'page-' . $id . '.php', 'page.php']
                    : ['single-' . $type . '-' . $post->post_name . '.php', 'single-' . $type . '.php', 'single.php'];
                $candidates = array_merge($candidates, $fallback, ['singular.php', 'index.php']);
            }
            $classic = '';
            foreach ($candidates as $name) {
                if (locate_template($name) !== '') { $classic = $name; break; }
            }
            $keys = [];
            if (function_exists('acf_get_field_groups')) {
                $screen = ['post_id' => $id, 'post_type' => $type, 'page_template' => $template, 'post_template' => $template];
                foreach (acf_get_field_groups($screen) as $group) {
                    $key = (string) $group['key'];
                    $keys[] = $key;
                    if (!isset($groups[$key])) {
                        $groups[$key] = ['label' => (string) $group['title'], 'fields' => $shape(acf_get_fields($group) ?: [])];
                    }
                }
            }
            $terms = [];
            foreach (get_object_taxonomies($type, 'objects') as $tax => $tax_obj) {
                if (!$tax_obj->public) continue;
                $assigned = get_the_terms($id, $tax);
                if (is_wp_error($assigned)) { $warnings[] = "terms: $type/$id/$tax"; continue; }
                if ($assigned) $terms[$tax] = array_map('intval', wp_list_pluck($assigned, 'term_id'));
            }
            $objects[] = ['url' => $link, 'kind' => 'post', 'type' => $type, 'id' => $id,
                'role' => $role, 'title' => get_the_title($id), 'template' => $template,
                'classic_candidate' => $classic, 'field_groups' => $keys, 'terms' => (object) $terms,
                'modified_gmt' => $post->post_modified_gmt];
        }
    } while (count($records) === 200);
    $archive = get_post_type_archive_link($type);
    if ($archive && $type !== 'post' && $definition->has_archive) {
        $objects[] = ['url' => $archive, 'kind' => 'archive', 'type' => $type, 'role' => 'archive'];
    }
}

foreach (get_taxonomies(['public' => true], 'objects') as $tax => $definition) {
    if (!is_taxonomy_viewable($definition)) continue;
    $terms = get_terms(['taxonomy' => $tax, 'hide_empty' => false]);
    if (is_wp_error($terms)) { $warnings[] = "taxonomy: $tax"; continue; }
    foreach ($terms as $term) {
        $link = get_term_link($term);
        if (is_wp_error($link)) continue;
        $objects[] = ['url' => $link, 'kind' => 'term', 'type' => $tax, 'id' => (int) $term->term_id,
            'parent' => (int) $term->parent, 'title' => $term->name, 'role' => 'taxonomy'];
    }
}
echo wp_json_encode(['schema' => 'wp-link-owners/1', 'site' => $home, 'theme' => get_stylesheet(),
    'objects' => $objects, 'groups' => (object) $groups, 'menu_locations' => (object) get_nav_menu_locations(),
    'warnings' => array_values(array_unique($warnings))], JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE);
