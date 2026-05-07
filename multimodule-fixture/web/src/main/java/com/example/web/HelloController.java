package com.example.web;

import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

/**
 * A second, independent REST controller.
 *
 * Purpose: provide cross-class diversity in the web module so the scanner
 * tests can assert that multiple @RestController classes are correctly detected
 * and that each is stored as a separate ClassNode with stereotype="controller".
 *
 * This class deliberately does NOT depend on GreetingService so it exercises
 * the case where a controller has no service injection (valid Spring pattern).
 */
@RestController
@RequestMapping("/api/hello")
public class HelloController {

    /** Simple health-check endpoint; returns a plain string. */
    @GetMapping
    public String hello() {
        return "Hello, World!";
    }

    /**
     * Personalised greeting endpoint.
     * Has a path variable and a string-formatting operation — non-trivial
     * (single statement, but the return expression is a method call with args,
     * not a plain field read or bare delegation).
     */
    @GetMapping("/{name}")
    public String greet(@PathVariable String name) {
        return String.format("Hello, %s!", name);
    }

    /** Liveness probe endpoint for use in container health checks. */
    @GetMapping("/health")
    public String health() {
        return "OK";
    }
}
