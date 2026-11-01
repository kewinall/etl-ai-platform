import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.math.BigDecimal;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.ResultSet;
import java.sql.Statement;
import java.util.HashSet;
import java.util.Objects;
import java.util.Properties;
import java.util.Set;

/** Independent, read-only exact five-row P0 decimal staging oracle. */
class P4RuntimeDecimalStageVerifier {
    private static boolean amount(BigDecimal actual, String expected) {
        return expected == null ? actual == null : actual != null
                && actual.compareTo(new BigDecimal(expected)) == 0
                && actual.scale() == 2;
    }

    public static void main(String[] args) throws Exception {
        if (args.length != 1 || !args[0].matches("stg_[0-9a-f]{32}")) {
            throw new IllegalArgumentException("fixed runtime staging table required");
        }
        String password = new BufferedReader(new InputStreamReader(System.in)).readLine();
        if (password == null || password.isEmpty() || password.length() > 128) {
            throw new IllegalArgumentException("verifier credential unavailable");
        }
        Class.forName("com.vertica.jdbc.Driver");
        Properties properties = new Properties();
        properties.setProperty("user", "etl_ai_trial_verifier");
        properties.setProperty("password", password);
        properties.setProperty("TLSmode", "disable");
        properties.setProperty("ConnectionLoadBalance", "0");
        properties.setProperty("Label", "WS0059_P4_DECIMAL_STAGE_VERIFY");
        Set<String> seen = new HashSet<>();
        try (Connection connection = DriverManager.getConnection(
                "jdbc:vertica://vertica-lab:5433/AIServer", properties)) {
            connection.setReadOnly(true);
            try (Statement statement = connection.createStatement()) {
                statement.setQueryTimeout(20);
                try (ResultSet rows = statement.executeQuery(
                        "SELECT c0001,c0002,c0003,c0004 FROM etl_ai_p4_stage."
                        + args[0])) {
                    while (rows.next()) {
                        String row = rows.getString(1);
                        String group = rows.getString(2);
                        BigDecimal value = rows.getBigDecimal(3);
                        long quantity = rows.getLong(4);
                        if (rows.wasNull() || row == null || !seen.add(row)
                                || seen.size() > 5) {
                            throw new IllegalStateException("decimal staging row invalid");
                        }
                        boolean correct = switch (row) {
                            case "A1" -> Objects.equals(group, "G1")
                                    && amount(value, "10.25") && quantity == 2;
                            case "A2" -> Objects.equals(group, "G1")
                                    && amount(value, null) && quantity == 1;
                            case "A3" -> Objects.equals(group, "G2")
                                    && amount(value, "0.00") && quantity == 0;
                            case "A4" -> Objects.equals(group, "G2")
                                    && amount(value, "-3.50") && quantity == 3;
                            case "A5" -> group == null
                                    && amount(value, "100.00") && quantity == 1;
                            default -> false;
                        };
                        if (!correct) {
                            throw new IllegalStateException("decimal staging oracle failed");
                        }
                    }
                }
            }
        }
        if (seen.size() != 5) {
            throw new IllegalStateException("decimal staging count failed");
        }
        System.out.println("{\"staging_rows\":5,\"value_oracle\":\"PASS\"," +
                "\"final_write\":false}");
    }
}
