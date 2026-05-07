# multimodule-fixture

Synthetic Spring Boot 3.x multi-module Maven project used as the integration-test
harness for `code-analyzer`. Every Phase 3–5 integration test runs the scanner
against this fixture.

## Module structure

```
multimodule-fixture/
├── pom.xml                  aggregator (packaging=pom, no Java sources)
├── domain/                  business-object layer
│   ├── pom.xml
│   └── src/main/java/com/example/domain/
│       ├── Greeting.java            @Data @Entity (Lombok + JPA)
│       └── GreetingRepository.java  @Repository Spring Data interface
└── web/                     REST + service layer
    ├── pom.xml              depends on domain module
    └── src/main/java/com/example/web/
        ├── GreetingApplication.java  @SpringBootApplication entry point
        ├── GreetingController.java   @RestController (4 endpoints)
        ├── GreetingService.java      @Service (calls GreetingRepository)
        └── HelloController.java      @RestController (cross-class diversity)
```

## What the fixture tests

| Feature | Class(es) | Test task |
|---|---|---|
| `packaging=pom` aggregator skip | `multimodule-fixture` parent | T098 |
| `@RestController` stereotype | `GreetingController`, `HelloController` | T059 |
| `@Service` stereotype | `GreetingService` | T059 |
| `@Repository` stereotype | `GreetingRepository` | T059 |
| Lombok-generated methods (`@Data`, `@Builder`, etc.) | `Greeting` | T059, T052 |
| Cross-module `DEPENDS_ON` edge | `web` → `domain` | T059 |
| Cross-module `INVOKES` edges | `GreetingService` → `GreetingRepository` | T059 |
| Non-trivial methods (enriched) | `GreetingService.save`, `.searchByKeyword`, `.createWithTimestamp` | T073 |
| Trivial methods (skipped) | `GreetingService.getAllGreetings`, `.findById`, `.countAll` | T073 |
| `src/test/java` absent | — | T059 (no test-source nodes) |

## Prerequisites

| Tool | Minimum version | Verify |
|---|---|---|
| Java | 17 LTS | `java -version` |
| Maven | 3.6+ | `mvn -v` |

`JAVA_HOME` must point to a Java 17+ JDK. With Homebrew on macOS:

```bash
export JAVA_HOME=/opt/homebrew/opt/openjdk@17/libexec/openjdk.jdk/Contents/Home
```

Add the line above to `~/.zshrc` (or `~/.bashrc`) to make it permanent.

## Compile

```bash
mvn -f multimodule-fixture/pom.xml -q compile
```

Expected outcome: silent success (exit 0). Spring Boot 3.3.0 and Lombok 1.18.32
are downloaded from Maven Central on the first run and cached in `~/.m2/repository`.
Subsequent runs are offline-capable if the local repository is populated.

## Notes

- The fixture has **no `src/test/java`** directories by design — the scanner must
  not produce nodes for test sources (FR-001 / G-1).
- The `target/` directories produced by `mvn compile` are gitignored via the
  root `.gitignore`.
- The fixture is intentionally tiny (4 Java classes). It is not a real application
  and does not start up correctly at runtime (no database configured). Its sole
  purpose is to produce `.class` files for jQAssistant to scan.
