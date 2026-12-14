# Repository Guidelines

## Project Structure & Module Organization

`VidaPlay` is currently an empty project directory with no application code, tests, assets, or dependency manifests. Keep project files inside this directory; neighboring projects under `C:\Projetos` are outside this guide’s scope.

When adding the initial implementation, group application code in `src/`, automated tests in `tests/`, and static resources in `assets/` where appropriate for the selected framework. Document the actual layout in `README.md` once established.

## Build, Test, and Development Commands

No build system, local server, or test runner is configured yet. Do not assume commands such as `npm test` or `make build` are available.

When introducing tooling, add reproducible install, development, build, and test commands to `README.md`. Commit the relevant dependency manifest and lockfile, and keep documented commands synchronized with the configuration.

## Coding Style & Naming Conventions

No language-specific style or formatter has been established. Follow the selected language’s standard conventions and configure formatting and linting alongside the first implementation. Use descriptive names, consistent indentation, and focused modules. Avoid introducing competing formatting tools.

## Testing Guidelines

No testing framework or coverage threshold exists. Add an appropriate test runner with the first testable feature. Name tests after the behavior they verify, cover important failure cases, and document how to run the suite. Run relevant checks before submitting changes.

## Commit & Pull Request Guidelines

The enclosing Git repository has no commits, so there is no existing commit-message convention. Use concise, imperative subjects, such as `Add initial application structure`.

Git currently resolves to `C:\Projetos`. Check `git status` carefully and stage explicit VidaPlay paths to avoid including neighboring projects. Pull requests should describe the change, explain validation performed, link relevant issues, and include screenshots for visible UI changes.

## Security & Configuration

Keep credentials and local environment files out of version control. When configuration is introduced, provide an example file containing placeholders and document required variables.