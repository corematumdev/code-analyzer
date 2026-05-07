package com.example.web;

import com.example.domain.Greeting;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;

/**
 * REST controller for greeting resources.
 *
 * Stereotype: @RestController — must be recognised by the scanner as
 * stereotype="controller" on the ClassNode (FR-002).
 *
 * @RequestMapping at the class level produces a RequestMapping value-object
 * on the ClassNode.  Each @GetMapping / @PostMapping on methods produces
 * per-method RequestMapping objects.  Both levels are asserted in T048.
 */
@RestController
@RequestMapping("/api/greetings")
public class GreetingController {

    private final GreetingService greetingService;

    public GreetingController(GreetingService greetingService) {
        this.greetingService = greetingService;
    }

    /** List all greetings. */
    @GetMapping
    public ResponseEntity<List<Greeting>> getAllGreetings() {
        return ResponseEntity.ok(greetingService.getAllGreetings());
    }

    /** Retrieve a single greeting by id; 404 if not found. */
    @GetMapping("/{id}")
    public ResponseEntity<Greeting> getGreetingById(@PathVariable Long id) {
        return greetingService.findById(id)
                .map(ResponseEntity::ok)
                .orElse(ResponseEntity.notFound().build());
    }

    /** Create a new greeting from the request body. */
    @PostMapping
    public ResponseEntity<Greeting> createGreeting(@RequestBody Greeting greeting) {
        Greeting saved = greetingService.save(greeting);
        return ResponseEntity.status(HttpStatus.CREATED).body(saved);
    }

    /** Search greetings by keyword; returns empty list when keyword is blank. */
    @GetMapping("/search")
    public ResponseEntity<List<Greeting>> searchGreetings(
            @RequestParam(required = false) String keyword) {
        return ResponseEntity.ok(greetingService.searchByKeyword(keyword));
    }
}
