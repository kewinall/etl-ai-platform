import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.math.BigDecimal;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.ResultSet;
import java.sql.Statement;
import java.util.Properties;

/** Independent, read-only oracle for one dedicated P4 runtime staging table. */
class P4RuntimeStageVerifier {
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
        properties.setProperty("Label", "WS0059_P4_RUNTIME_STAGE_VERIFY");
        try (Connection connection = DriverManager.getConnection(
                "jdbc:vertica://vertica-lab:5433/AIServer", properties)) {
            connection.setReadOnly(true);
            try (Statement statement = connection.createStatement()) {
                statement.setQueryTimeout(20);
                try (ResultSet rows = statement.executeQuery(
                        "SELECT c0001,c0002 FROM etl_ai_p4_stage." + args[0])) {
                    if (!rows.next() || !"001".equals(rows.getString(1)) ||
                            rows.getBigDecimal(2) == null ||
                            rows.getBigDecimal(2).compareTo(new BigDecimal("10.25")) != 0 ||
                            rows.next()) {
                        throw new IllegalStateException("runtime staging oracle failed");
                    }
                }
            }
        }
        System.out.println("{\"staging_rows\":1,\"value_oracle\":\"PASS\"," +
                "\"final_write\":false}");
    }
}
