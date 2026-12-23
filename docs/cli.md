# CLI Reference

## Contents

- [Commands](#commands)
- [Template sources](#template-sources)
- [Initialize a template](#initialize-a-template)
- [Trusted templates](#trusted-templates)
- [Validate a template](#validate-a-template)

## Commands

```bash
sprout init [directory]
sprout add <template-source> [--name <trusted-name>]
sprout list
sprout new <template> <project-path> [--force] [--<question-flag> <value> ...]
sprout validate [template] [--json] [--no-strict-coverage]
```

## Template sources

`sprout new` accepts a local template path, a Git URL, `owner/repo` GitHub shorthand, or a trusted alias registered with `sprout add`.

For a template inside a repository subdirectory, use `owner/repo/path/to/template` or `<git-url>#path/to/template`. Only that subdirectory is checked out.

Pass values for question flags to skip those prompts:

```bash
sprout new <template-path> <project-path> --project-name demo
```

Run `sprout new <template> --help` to inspect template-specific flags.

## Initialize a template

Create a minimal `sprout.py` and `template/README.md.jinja` scaffold in the current directory:

```bash
sprout init
```

Pass a directory path to initialize it elsewhere. Existing scaffold files are never overwritten.

## Trusted templates

Store a reusable alias for any supported template source:

```bash
sprout add <template-source> --name <alias>
sprout new <alias> <project-path>
sprout list
```

## Validate a template

Check manifest loading, template syntax, generated scenarios, and template file coverage:

```bash
sprout validate
sprout validate ./my-template --json
sprout validate ./my-template --no-strict-coverage
```
