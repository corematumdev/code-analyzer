package com.example.web;

import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.boot.autoconfigure.domain.EntityScan;

/**
 * Spring Boot application entry point for the web module.
 *
 * @EntityScan is required because the Greeting entity lives in the domain
 * module (com.example.domain), outside this module's own package hierarchy.
 * Without it, Spring Boot's auto-configuration would not detect the entity.
 */
@SpringBootApplication
@EntityScan(basePackages = "com.example.domain")
public class GreetingApplication {

    public static void main(String[] args) {
        SpringApplication.run(GreetingApplication.class, args);
    }
}
