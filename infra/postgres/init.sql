-- Runs once when the database volume is first created.
CREATE EXTENSION IF NOT EXISTS vector;
CREATE DATABASE nexus_demo;
CREATE DATABASE nexus_test;
\connect nexus_test
CREATE EXTENSION IF NOT EXISTS vector;
