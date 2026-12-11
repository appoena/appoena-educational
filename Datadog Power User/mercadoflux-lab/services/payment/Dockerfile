FROM maven:3.9.11-eclipse-temurin-21 AS build
WORKDIR /src
COPY pom.xml ./
COPY src ./src
RUN mvn -q -DskipTests package
FROM eclipse-temurin:21-jre-jammy
WORKDIR /app
COPY --from=build /src/target/payment-2.0.0.jar /app/payment.jar
USER 10001
EXPOSE 8003
ENTRYPOINT ["java","-jar","/app/payment.jar"]
