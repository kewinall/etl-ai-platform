import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.math.BigDecimal;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.ResultSet;
import java.sql.Statement;
import java.util.HashMap;
import java.util.Map;
import java.util.Properties;

/** Independent, read-only P0 customer COUNT_ROWS staging oracle. */
class P4RuntimeCustomerStageVerifier {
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
        properties.setProperty("Label", "WS0059_P4_CUSTOMER_STAGE_VERIFY");
        Map<String, BigDecimal> observed = new HashMap<>();
        try (Connection connection = DriverManager.getConnection(
                "jdbc:vertica://vertica-lab:5433/AIServer", properties)) {
            connection.setReadOnly(true);
            try (Statement statement = connection.createStatement()) {
                statement.setQueryTimeout(20);
                try (ResultSet rows = statement.executeQuery(
                        "SELECT c0001,c0002 FROM etl_ai_p4_stage." + args[0])) {
                    while (rows.next()) {
                        String region = rows.getString(1);
                        BigDecimal count = rows.getBigDecimal(2);
                        if (region == null || count == null ||
                                observed.putIfAbsent(region, count) != null ||
                                observed.size() > 2) {
                            throw new IllegalStateException("customer staging rows invalid");
                        }
                    }
                }
            }
        }
        if (observed.size() != 2 ||
                observed.get("北區") == null ||
                observed.get("北區").compareTo(BigDecimal.ONE) != 0 ||
                observed.get("南區") == null ||
                observed.get("南區").compareTo(new BigDecimal("2")) != 0) {
            throw new IllegalStateException("customer staging oracle failed");
        }
        System.out.println("{\"staging_rows\":2,\"value_oracle\":\"PASS\"," +
                "\"final_write\":false}");
    }
}
